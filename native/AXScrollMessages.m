#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#import <Foundation/Foundation.h>

static id Attr(AXUIElementRef element, CFStringRef name) {
    CFTypeRef value = NULL;
    if (AXUIElementCopyAttributeValue(element, name, &value) != kAXErrorSuccess || value == NULL) return nil;
    return CFBridgingRelease(value);
}

static NSString *Role(AXUIElementRef element) {
    id value = Attr(element, kAXRoleAttribute);
    return [value isKindOfClass:[NSString class]] ? value : nil;
}

static CGSize ElementSize(AXUIElementRef element) {
    id raw = Attr(element, kAXSizeAttribute);
    CGSize size = CGSizeZero;
    if (raw && CFGetTypeID((__bridge CFTypeRef)raw) == AXValueGetTypeID()) {
        AXValueGetValue((__bridge AXValueRef)raw, kAXValueCGSizeType, &size);
    }
    return size;
}

static void FindScrollAreas(AXUIElementRef element, NSInteger depth, NSMutableArray *areas) {
    if (depth > 14) return;
    if ([Role(element) isEqualToString:(__bridge NSString *)kAXScrollAreaRole]) {
        [areas addObject:(__bridge id)element];
        return;
    }
    id children = Attr(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    for (id child in children) FindScrollAreas((__bridge AXUIElementRef)child, depth + 1, areas);
}

static AXUIElementRef LargestWindow(AXUIElementRef appElement) {
    id windows = Attr(appElement, kAXWindowsAttribute);
    if (![windows isKindOfClass:[NSArray class]]) return NULL;
    AXUIElementRef largest = NULL;
    CGFloat largestArea = 0;
    for (id windowObject in windows) {
        AXUIElementRef window = (__bridge AXUIElementRef)windowObject;
        CGSize size = ElementSize(window);
        CGFloat area = size.width * size.height;
        if (area > largestArea) {
            largestArea = area;
            largest = window;
        }
    }
    return largest;
}

static NSRunningApplication *FindApplication(NSArray<NSString *> *names) {
    for (NSRunningApplication *app in NSWorkspace.sharedWorkspace.runningApplications) {
        NSString *name = app.localizedName ?: @"";
        for (NSString *candidate in names) {
            if ([name localizedCaseInsensitiveCompare:candidate] == NSOrderedSame) return app;
        }
    }
    return nil;
}

static int Emit(NSDictionary *payload, int code) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:payload options:NSJSONWritingPrettyPrinted error:nil];
    NSFileHandle *output = [NSFileHandle fileHandleWithStandardOutput];
    [output writeData:data];
    [output writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]];
    return code;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        double requested = -1;
        BOOL getOnly = NO;
        NSMutableArray<NSString *> *names = [NSMutableArray array];
        for (NSInteger index = 1; index < argc; index++) {
            NSString *argument = [NSString stringWithUTF8String:argv[index]];
            if ([argument isEqualToString:@"--value"] && index + 1 < argc) {
                requested = [[NSString stringWithUTF8String:argv[++index]] doubleValue];
            } else if ([argument isEqualToString:@"--get"]) {
                getOnly = YES;
            } else {
                [names addObject:argument];
            }
        }
        if (!getOnly && (requested < 0 || requested > 1)) {
            return Emit(@{ @"ok": @NO, @"error": @"Scroll value must be within 0..1" }, 2);
        }
        if (!AXIsProcessTrusted()) return Emit(@{ @"ok": @NO, @"error": @"Accessibility permission missing" }, 2);
        NSRunningApplication *application = FindApplication(names);
        if (!application) return Emit(@{ @"ok": @NO, @"error": @"WeCom was not found" }, 2);

        AXUIElementRef appElement = AXUIElementCreateApplication(application.processIdentifier);
        NSMutableArray *areas = [NSMutableArray array];
        AXUIElementRef mainWindow = LargestWindow(appElement);
        FindScrollAreas(mainWindow ?: appElement, 0, areas);
        AXUIElementRef targetBar = NULL;
        for (id areaObject in areas) {
            AXUIElementRef area = (__bridge AXUIElementRef)areaObject;
            CGSize areaSize = ElementSize(area);
            if (areaSize.width < 450 || areaSize.height < 250) continue;
            id children = Attr(area, kAXChildrenAttribute);
            if (![children isKindOfClass:[NSArray class]]) continue;
            BOOL hasWideTable = false;
            AXUIElementRef verticalBar = NULL;
            for (id childObject in children) {
                AXUIElementRef child = (__bridge AXUIElementRef)childObject;
                CGSize childSize = ElementSize(child);
                NSString *role = Role(child);
                if ([role isEqualToString:(__bridge NSString *)kAXTableRole] && childSize.width >= 450) hasWideTable = true;
                if ([role isEqualToString:(__bridge NSString *)kAXScrollBarRole]) {
                    NSString *orientation = Attr(child, kAXOrientationAttribute);
                    if ([orientation isEqualToString:(__bridge NSString *)kAXVerticalOrientationValue]) verticalBar = child;
                }
            }
            if (hasWideTable && verticalBar) {
                targetBar = verticalBar;
                break;
            }
        }
        if (!targetBar) {
            CFRelease(appElement);
            return Emit(@{ @"ok": @NO, @"error": @"Guarded message scrollbar not found" }, 2);
        }
        id previous = Attr(targetBar, kAXValueAttribute) ?: @0;
        if (getOnly) {
            CFRelease(appElement);
            return Emit(@{
                @"ok": @YES,
                @"action": @"read_message_scroll_position",
                @"value": previous,
                @"communication_action": @NO
            }, 0);
        }
        AXError result = AXUIElementSetAttributeValue(targetBar, kAXValueAttribute, (__bridge CFTypeRef)@(requested));
        CFRelease(appElement);
        if (result != kAXErrorSuccess) {
            return Emit(@{ @"ok": @NO, @"error": @"Setting message scrollbar failed", @"ax_error": @(result) }, 1);
        }
        return Emit(@{
            @"ok": @YES,
            @"action": @"scroll_existing_message_history",
            @"previous_value": previous,
            @"requested_value": @(requested),
            @"communication_action": @NO
        }, 0);
    }
}
