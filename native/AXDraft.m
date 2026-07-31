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

static NSString *NormalizedText(NSString *value) {
    if (![value isKindOfClass:[NSString class]]) return @"";
    NSArray *parts = [value componentsSeparatedByCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    return [[parts filteredArrayUsingPredicate:[NSPredicate predicateWithBlock:^BOOL(NSString *part, NSDictionary *_) {
        return part.length > 0;
    }]] componentsJoinedByString:@" "];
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

static void FindTables(AXUIElementRef element, NSInteger depth, NSMutableArray *tables) {
    if (depth > 14) return;
    if ([Role(element) isEqualToString:(__bridge NSString *)kAXTableRole]) {
        [tables addObject:(__bridge id)element];
        return;
    }
    id children = Attr(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    for (id childObject in children) {
        FindTables((__bridge AXUIElementRef)childObject, depth + 1, tables);
    }
}

static NSArray *ConversationRows(AXUIElementRef table) {
    id children = Attr(table, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return @[];
    NSMutableArray *rows = [NSMutableArray array];
    for (id childObject in children) {
        AXUIElementRef child = (__bridge AXUIElementRef)childObject;
        CGSize size = AXElementSize(child);
        if ([Role(child) isEqualToString:(__bridge NSString *)kAXRowRole]
            && size.width >= 180 && size.width <= 400
            && size.height >= 50 && size.height <= 90) {
            [rows addObject:childObject];
        }
    }
    return rows;
}

static void CollectStaticText(AXUIElementRef element, NSInteger depth, NSMutableArray *texts) {
    if (depth > 8) return;
    if ([Role(element) isEqualToString:(__bridge NSString *)kAXStaticTextRole]) {
        id value = Attr(element, kAXValueAttribute) ?: Attr(element, kAXTitleAttribute);
        NSString *text = NormalizedText([value isKindOfClass:[NSString class]] ? value : nil);
        if (text.length > 0 && text.length <= 300) [texts addObject:text];
    }
    id children = Attr(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    for (id childObject in children) {
        CollectStaticText((__bridge AXUIElementRef)childObject, depth + 1, texts);
    }
}

static BOOL SelectedConversationMatches(AXUIElementRef root, NSString *expectedTitle) {
    NSMutableArray *tables = [NSMutableArray array];
    FindTables(root, 0, tables);
    for (id tableObject in tables) {
        AXUIElementRef table = (__bridge AXUIElementRef)tableObject;
        CGSize tableSize = AXElementSize(table);
        if (tableSize.width < 180 || tableSize.width > 400) continue;
        for (id rowObject in ConversationRows(table)) {
            AXUIElementRef row = (__bridge AXUIElementRef)rowObject;
            id selected = Attr(row, kAXSelectedAttribute);
            if (![selected isKindOfClass:[NSNumber class]] || ![selected boolValue]) continue;
            NSMutableArray *texts = [NSMutableArray array];
            CollectStaticText(row, 0, texts);
            NSString *expected = [NormalizedText(expectedTitle) lowercaseString];
            for (NSString *text in texts) {
                if ([[NormalizedText(text) lowercaseString] isEqualToString:expected]) return YES;
            }
            return NO;
        }
    }
    return NO;
}

static void CollectComposers(
    AXUIElementRef element,
    NSInteger depth,
    CGRect windowFrame,
    NSMutableArray *composers
) {
    if (depth > 16) return;
    if ([Role(element) isEqualToString:(__bridge NSString *)kAXTextAreaRole]) {
        Boolean valueSettable = false;
        id enabled = Attr(element, kAXEnabledAttribute);
        CGPoint point = AXElementPosition(element);
        CGSize size = AXElementSize(element);
        BOOL inComposerRegion = point.x >= CGRectGetMinX(windowFrame) + 300
            && point.y >= CGRectGetMinY(windowFrame) + windowFrame.size.height * 0.5
            && size.width >= 250 && size.height >= 30
            && CGRectGetMaxX((CGRect){point, size}) <= CGRectGetMaxX(windowFrame) + 2
            && CGRectGetMaxY((CGRect){point, size}) <= CGRectGetMaxY(windowFrame) + 2;
        AXError settableResult = AXUIElementIsAttributeSettable(
            element, kAXValueAttribute, &valueSettable
        );
        if (inComposerRegion && [enabled boolValue]
            && settableResult == kAXErrorSuccess && valueSettable) {
            [composers addObject:(__bridge id)element];
        }
    }
    id children = Attr(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    for (id childObject in children) {
        CollectComposers(
            (__bridge AXUIElementRef)childObject,
            depth + 1,
            windowFrame,
            composers
        );
    }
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
        if (!SelectedConversationMatches(appElement, expectedTitle)) {
            CFRelease(appElement);
            return Emit(@{ @"ok": @NO, @"code": @"conversation_mismatch" }, 3);
        }

        CGRect windowFrame = {AXElementPosition(window), AXElementSize(window)};
        NSMutableArray *composers = [NSMutableArray array];
        CollectComposers(window, 0, windowFrame, composers);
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
