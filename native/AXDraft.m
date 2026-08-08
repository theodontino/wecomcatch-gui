#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#import <Foundation/Foundation.h>

static id Attr(AXUIElementRef element, CFStringRef name) {
    CFTypeRef value = NULL;
    if (AXUIElementCopyAttributeValue(element, name, &value) != kAXErrorSuccess || value == NULL) {
        return nil;
    }
    return CFBridgingRelease(value);
}

static NSString *Role(AXUIElementRef element) {
    id value = Attr(element, kAXRoleAttribute);
    return [value isKindOfClass:[NSString class]] ? value : nil;
}

static NSString *ElementText(AXUIElementRef element) {
    for (id attributeName in @[
        (__bridge NSString *)kAXValueAttribute,
        (__bridge NSString *)kAXTitleAttribute,
        (__bridge NSString *)kAXDescriptionAttribute
    ]) {
        id value = Attr(element, (__bridge CFStringRef)attributeName);
        if ([value isKindOfClass:[NSString class]] && [value length] > 0) return value;
    }
    return nil;
}

static NSString *NormalizedText(NSString *value) {
    if (![value isKindOfClass:[NSString class]]) return @"";
    NSArray *parts = [value componentsSeparatedByCharactersInSet:
        NSCharacterSet.whitespaceAndNewlineCharacterSet];
    NSPredicate *nonEmpty = [NSPredicate predicateWithBlock:^BOOL(NSString *part, NSDictionary *_) {
        return part.length > 0;
    }];
    return [[[parts filteredArrayUsingPredicate:nonEmpty] componentsJoinedByString:@" "]
        lowercaseString];
}

static CGSize AXElementSize(AXUIElementRef element) {
    id raw = Attr(element, kAXSizeAttribute);
    CGSize size = CGSizeZero;
    if (raw && CFGetTypeID((__bridge CFTypeRef)raw) == AXValueGetTypeID()) {
        AXValueGetValue((__bridge AXValueRef)raw, kAXValueCGSizeType, &size);
    }
    return size;
}

static CGPoint AXElementPosition(AXUIElementRef element) {
    id raw = Attr(element, kAXPositionAttribute);
    CGPoint point = CGPointZero;
    if (raw && CFGetTypeID((__bridge CFTypeRef)raw) == AXValueGetTypeID()) {
        AXValueGetValue((__bridge AXValueRef)raw, kAXValueCGPointType, &point);
    }
    return point;
}

static NSRunningApplication *FindApplication(NSArray<NSString *> *names) {
    for (NSRunningApplication *application in NSWorkspace.sharedWorkspace.runningApplications) {
        NSString *runningName = application.localizedName ?: @"";
        for (NSString *candidate in names) {
            if ([runningName localizedCaseInsensitiveCompare:candidate] == NSOrderedSame) return application;
        }
    }
    return nil;
}

static AXUIElementRef LargestWindow(AXUIElementRef appElement) {
    id windows = Attr(appElement, kAXWindowsAttribute);
    if (![windows isKindOfClass:[NSArray class]]) return NULL;
    AXUIElementRef largest = NULL;
    CGFloat largestArea = 0;
    for (id windowObject in windows) {
        AXUIElementRef window = (__bridge AXUIElementRef)windowObject;
        CGSize size = AXElementSize(window);
        CGFloat area = size.width * size.height;
        if (area > largestArea) {
            largestArea = area;
            largest = window;
        }
    }
    return largest;
}

static BOOL IsExpectedHeaderTitle(
    AXUIElementRef element,
    NSString *expectedTitle,
    CGRect headerRegion
) {
    NSString *text = ElementText(element);
    if (![NormalizedText(text) isEqualToString:NormalizedText(expectedTitle)]) return NO;
    CGRect frame = (CGRect){AXElementPosition(element), AXElementSize(element)};
    return CGRectIntersectsRect(frame, headerRegion);
}

static BOOL NearbyContainsExpectedHeaderTitle(
    AXUIElementRef element,
    NSInteger depth,
    NSString *expectedTitle,
    CGRect headerRegion
) {
    if (depth > 4) return NO;
    if (IsExpectedHeaderTitle(element, expectedTitle, headerRegion)) return YES;
    id children = Attr(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return NO;
    NSUInteger childLimit = MIN([(NSArray *)children count], 32);
    for (NSUInteger index = 0; index < childLimit; index++) {
        if (NearbyContainsExpectedHeaderTitle(
            (__bridge AXUIElementRef)children[index],
            depth + 1,
            expectedTitle,
            headerRegion
        )) return YES;
    }
    return NO;
}

static BOOL HeaderContainsExpectedTitle(CGRect windowFrame, NSString *expectedTitle) {
    static const CGFloat xRatios[] = {0.28, 0.36, 0.48, 0.62, 0.78, 0.90};
    static const CGFloat yRatios[] = {0.06, 0.10, 0.14, 0.18};
    CGRect headerRegion = CGRectMake(
        CGRectGetMinX(windowFrame) + windowFrame.size.width * 0.22,
        CGRectGetMinY(windowFrame),
        windowFrame.size.width * 0.78,
        windowFrame.size.height * 0.22
    );
    AXUIElementRef systemWide = AXUIElementCreateSystemWide();
    for (NSUInteger xIndex = 0; xIndex < sizeof(xRatios) / sizeof(CGFloat); xIndex++) {
        for (NSUInteger yIndex = 0; yIndex < sizeof(yRatios) / sizeof(CGFloat); yIndex++) {
            CGPoint point = CGPointMake(
                CGRectGetMinX(windowFrame) + windowFrame.size.width * xRatios[xIndex],
                CGRectGetMinY(windowFrame) + windowFrame.size.height * yRatios[yIndex]
            );
            AXUIElementRef hit = NULL;
            if (AXUIElementCopyElementAtPosition(systemWide, point.x, point.y, &hit)
                != kAXErrorSuccess || hit == NULL) continue;
            BOOL matched = NO;
            id currentObject = (__bridge id)hit;
            for (NSInteger depth = 0; currentObject && depth <= 6 && !matched; depth++) {
                AXUIElementRef current = (__bridge AXUIElementRef)currentObject;
                matched = NearbyContainsExpectedHeaderTitle(
                    current, 0, expectedTitle, headerRegion
                );
                currentObject = Attr(current, kAXParentAttribute);
            }
            CFRelease(hit);
            if (matched) {
                CFRelease(systemWide);
                return YES;
            }
        }
    }
    CFRelease(systemWide);
    return NO;
}

static BOOL IsComposerCandidate(AXUIElementRef element, CGRect windowFrame) {
    if (![Role(element) isEqualToString:(__bridge NSString *)kAXTextAreaRole]) return NO;
    id enabled = Attr(element, kAXEnabledAttribute);
    if ([enabled isKindOfClass:[NSNumber class]] && ![enabled boolValue]) return NO;

    Boolean valueSettable = false;
    if (AXUIElementIsAttributeSettable(element, kAXValueAttribute, &valueSettable) != kAXErrorSuccess
        || !valueSettable) return NO;

    CGPoint point = AXElementPosition(element);
    CGSize size = AXElementSize(element);
    CGRect frame = (CGRect){point, size};
    CGRect composerRegion = CGRectMake(
        CGRectGetMinX(windowFrame) + windowFrame.size.width * 0.22,
        CGRectGetMinY(windowFrame) + windowFrame.size.height * 0.55,
        windowFrame.size.width * 0.78,
        windowFrame.size.height * 0.45
    );
    return size.width >= 200 && size.height >= 24
        && CGRectIntersectsRect(frame, composerRegion)
        && CGRectContainsRect(CGRectInset(windowFrame, -2, -2), frame);
}

static void AddUniqueComposer(AXUIElementRef element, NSMutableArray *composers) {
    for (id existingObject in composers) {
        if (CFEqual((__bridge CFTypeRef)existingObject, element)) return;
    }
    [composers addObject:(__bridge id)element];
}

static void CollectComposerFromParentChain(
    AXUIElementRef element,
    CGRect windowFrame,
    NSMutableArray *composers
) {
    id currentObject = (__bridge id)element;
    for (NSInteger depth = 0; currentObject && depth <= 8; depth++) {
        AXUIElementRef current = (__bridge AXUIElementRef)currentObject;
        if (IsComposerCandidate(current, windowFrame)) {
            AddUniqueComposer(current, composers);
        }
        currentObject = Attr(current, kAXParentAttribute);
    }
}

static void CollectNearbyComposers(
    AXUIElementRef element,
    NSInteger depth,
    CGRect windowFrame,
    NSMutableArray *composers
) {
    if (depth > 3) return;
    if (IsComposerCandidate(element, windowFrame)) {
        AddUniqueComposer(element, composers);
        return;
    }
    id children = Attr(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    NSUInteger childLimit = MIN([(NSArray *)children count], 32);
    for (NSUInteger index = 0; index < childLimit; index++) {
        CollectNearbyComposers(
            (__bridge AXUIElementRef)children[index],
            depth + 1,
            windowFrame,
            composers
        );
    }
}

static NSArray *ComposerCandidatesAtKnownRegion(CGRect windowFrame) {
    static const CGFloat xRatios[] = {0.46, 0.62, 0.78, 0.90};
    static const CGFloat yRatios[] = {0.72, 0.80, 0.87, 0.93};
    NSMutableArray *composers = [NSMutableArray array];
    AXUIElementRef systemWide = AXUIElementCreateSystemWide();
    for (NSUInteger xIndex = 0; xIndex < sizeof(xRatios) / sizeof(CGFloat); xIndex++) {
        for (NSUInteger yIndex = 0; yIndex < sizeof(yRatios) / sizeof(CGFloat); yIndex++) {
            AXUIElementRef hit = NULL;
            CGPoint point = CGPointMake(
                CGRectGetMinX(windowFrame) + windowFrame.size.width * xRatios[xIndex],
                CGRectGetMinY(windowFrame) + windowFrame.size.height * yRatios[yIndex]
            );
            if (AXUIElementCopyElementAtPosition(systemWide, point.x, point.y, &hit)
                != kAXErrorSuccess || hit == NULL) continue;
            CollectComposerFromParentChain(hit, windowFrame, composers);
            if (composers.count == 0) {
                CollectNearbyComposers(hit, 0, windowFrame, composers);
            }
            CFRelease(hit);
        }
    }
    CFRelease(systemWide);
    return composers;
}

static int Emit(NSDictionary *payload, int exitCode) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:payload options:0 error:nil];
    NSFileHandle *output = [NSFileHandle fileHandleWithStandardOutput];
    [output writeData:data];
    [output writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]];
    return exitCode;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSString *expectedTitle = nil;
        NSMutableArray<NSString *> *names = [NSMutableArray array];
        for (NSInteger index = 1; index < argc; index++) {
            NSString *argument = [NSString stringWithUTF8String:argv[index]];
            if ([argument isEqualToString:@"--expected-title"] && index + 1 < argc) {
                expectedTitle = [NSString stringWithUTF8String:argv[++index]];
            } else {
                [names addObject:argument];
            }
        }
        NSData *input = [[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
        NSString *draft = [[NSString alloc] initWithData:input encoding:NSUTF8StringEncoding];
        if (!expectedTitle.length || !draft.length || draft.length > 10000) {
            return Emit(@{ @"ok": @NO, @"code": @"invalid_request" }, 2);
        }
        if (!AXIsProcessTrusted()) {
            return Emit(@{ @"ok": @NO, @"code": @"accessibility_unavailable" }, 2);
        }
        NSRunningApplication *application = FindApplication(names);
        if (!application) return Emit(@{ @"ok": @NO, @"code": @"wecom_not_found" }, 2);

        [application activateWithOptions:NSApplicationActivateAllWindows];
        [NSThread sleepForTimeInterval:0.1];
        AXUIElementRef appElement = AXUIElementCreateApplication(application.processIdentifier);
        AXUIElementRef window = LargestWindow(appElement);
        if (!window) {
            CFRelease(appElement);
            return Emit(@{ @"ok": @NO, @"code": @"composer_not_found" }, 2);
        }
        CGRect windowFrame = (CGRect){AXElementPosition(window), AXElementSize(window)};
        if (!HeaderContainsExpectedTitle(windowFrame, expectedTitle)) {
            CFRelease(appElement);
            return Emit(@{ @"ok": @NO, @"code": @"conversation_mismatch" }, 3);
        }
        NSArray *composers = ComposerCandidatesAtKnownRegion(windowFrame);
        if (composers.count != 1) {
            CFRelease(appElement);
            return Emit(@{
                @"ok": @NO,
                @"code": @"composer_not_found",
                @"candidate_count": @(composers.count)
            }, 3);
        }
        AXUIElementRef composer = (__bridge AXUIElementRef)composers.firstObject;
        id existing = Attr(composer, kAXValueAttribute);
        if ([existing isKindOfClass:[NSString class]] && [existing length] > 0) {
            CFRelease(appElement);
            return Emit(@{ @"ok": @NO, @"code": @"existing_draft_present" }, 3);
        }

        AXError setResult = AXUIElementSetAttributeValue(
            composer, kAXValueAttribute, (__bridge CFTypeRef)draft
        );
        id verified = Attr(composer, kAXValueAttribute);
        if (setResult != kAXErrorSuccess
            || ![verified isKindOfClass:[NSString class]]
            || ![verified isEqualToString:draft]) {
            CFRelease(appElement);
            return Emit(@{ @"ok": @NO, @"code": @"draft_fill_failed" }, 1);
        }
        Boolean focusSettable = false;
        if (AXUIElementIsAttributeSettable(composer, kAXFocusedAttribute, &focusSettable) == kAXErrorSuccess
            && focusSettable) {
            AXUIElementSetAttributeValue(composer, kAXFocusedAttribute, kCFBooleanTrue);
        }
        CFRelease(appElement);
        return Emit(@{
            @"ok": @YES,
            @"action": @"fill_existing_conversation_draft",
            @"draft_length": @(draft.length),
            @"message_sent": @NO,
            @"send_action_available": @NO
        }, 0);
    }
}
