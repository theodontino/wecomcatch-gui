#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#import <Foundation/Foundation.h>

static BOOL VisibleMessageRowsOnly = NO;
static BOOL CurrentConversationOnly = NO;

static id AXAttribute(AXUIElementRef element, CFStringRef name) {
    CFTypeRef value = NULL;
    if (AXUIElementCopyAttributeValue(element, name, &value) != kAXErrorSuccess || value == NULL) {
        return nil;
    }
    return CFBridgingRelease(value);
}

static NSString *AXString(AXUIElementRef element, CFStringRef name) {
    id value = AXAttribute(element, name);
    if ([value isKindOfClass:[NSString class]]) return value;
    if ([value isKindOfClass:[NSNumber class]]) return [value stringValue];
    return nil;
}

static NSDictionary *AXPointValue(id value) {
    if (!value || CFGetTypeID((__bridge CFTypeRef)value) != AXValueGetTypeID()) return nil;
    CGPoint point = CGPointZero;
    if (!AXValueGetValue((__bridge AXValueRef)value, kAXValueCGPointType, &point)) return nil;
    return @{ @"x": @(point.x), @"y": @(point.y) };
}

static NSDictionary *AXSizeValue(id value) {
    if (!value || CFGetTypeID((__bridge CFTypeRef)value) != AXValueGetTypeID()) return nil;
    CGSize size = CGSizeZero;
    if (!AXValueGetValue((__bridge AXValueRef)value, kAXValueCGSizeType, &size)) return nil;
    return @{ @"width": @(size.width), @"height": @(size.height) };
}

static void SetIfPresent(NSMutableDictionary *target, NSString *key, id value) {
    if (value != nil) target[key] = value;
}

static NSNumber *AXChildIndex(AXUIElementRef table, AXUIElementRef child) {
    CFTypeRef value = NULL;
    AXError error = AXUIElementCopyParameterizedAttributeValue(
        table,
        CFSTR("AXIndexForChildUIElement"),
        child,
        &value
    );
    if (error != kAXErrorSuccess || value == NULL) return nil;
    return CFBridgingRelease(value);
}

static BOOL RoleNeedsFrame(NSString *role) {
    return [role isEqualToString:(__bridge NSString *)kAXWindowRole]
        || [role isEqualToString:(__bridge NSString *)kAXScrollAreaRole]
        || [role isEqualToString:(__bridge NSString *)kAXTableRole]
        || [role isEqualToString:(__bridge NSString *)kAXScrollBarRole]
        || [role isEqualToString:(__bridge NSString *)kAXRowRole]
        || [role isEqualToString:(__bridge NSString *)kAXStaticTextRole]
        || [role isEqualToString:(__bridge NSString *)kAXTextAreaRole]
        || [role isEqualToString:(__bridge NSString *)kAXTextFieldRole]
        || [role isEqualToString:(__bridge NSString *)kAXButtonRole];
}

static BOOL RoleNeedsText(NSString *role) {
    return [role isEqualToString:(__bridge NSString *)kAXStaticTextRole]
        || [role isEqualToString:(__bridge NSString *)kAXTextAreaRole]
        || [role isEqualToString:(__bridge NSString *)kAXTextFieldRole]
        || [role isEqualToString:(__bridge NSString *)kAXButtonRole]
        || [role isEqualToString:(__bridge NSString *)kAXScrollBarRole]
        || [role isEqualToString:(__bridge NSString *)kAXWindowRole];
}

static NSDictionary *DumpElement(AXUIElementRef element, NSInteger depth, NSInteger maxDepth, NSInteger maxChildren, CGRect parentViewport) {
    NSMutableDictionary *node = [NSMutableDictionary dictionary];
    NSString *role = AXString(element, kAXRoleAttribute);
    SetIfPresent(node, @"role", role);

    if (RoleNeedsText(role)) {
        SetIfPresent(node, @"title", AXString(element, kAXTitleAttribute));
        SetIfPresent(node, @"value", AXString(element, kAXValueAttribute));
        SetIfPresent(node, @"description", AXString(element, kAXDescriptionAttribute));
    }
    if ([role isEqualToString:(__bridge NSString *)kAXTextAreaRole]) {
        SetIfPresent(node, @"focused", AXAttribute(element, kAXFocusedAttribute));
    }
    if ([role isEqualToString:(__bridge NSString *)kAXRowRole]) {
        SetIfPresent(node, @"selected", AXAttribute(element, kAXSelectedAttribute));
    }
    if ([role isEqualToString:(__bridge NSString *)kAXScrollBarRole]) {
        SetIfPresent(node, @"orientation", AXString(element, kAXOrientationAttribute));
    }

    CGRect elementFrame = CGRectNull;
    if (RoleNeedsFrame(role)) {
        NSDictionary *point = AXPointValue(AXAttribute(element, kAXPositionAttribute));
        NSDictionary *size = AXSizeValue(AXAttribute(element, kAXSizeAttribute));
        SetIfPresent(node, @"position", point);
        SetIfPresent(node, @"size", size);
        if (point && size) {
            elementFrame = CGRectMake([point[@"x"] doubleValue], [point[@"y"] doubleValue],
                                      [size[@"width"] doubleValue], [size[@"height"] doubleValue]);
        }
    }

    NSMutableArray *dumpedChildren = [NSMutableArray array];
    BOOL isTable = [role isEqualToString:(__bridge NSString *)kAXTableRole];
    BOOL skipIrrelevantTable = CurrentConversationOnly
        && isTable
        && !CGRectIsNull(elementFrame)
        && !((elementFrame.size.width >= 180 && elementFrame.size.width <= 400)
             || elementFrame.size.width >= 450);

    if (depth < maxDepth && !skipIrrelevantTable) {
        id children = AXAttribute(element, kAXChildrenAttribute);
        if ([children isKindOfClass:[NSArray class]]) {
            CGRect childViewport = parentViewport;
            if ([role isEqualToString:(__bridge NSString *)kAXScrollAreaRole]) {
                childViewport = elementFrame;
            }
            BOOL tableWideEnough = isTable && !CGRectIsNull(elementFrame) && elementFrame.size.width >= 450;
            BOOL filterMessageRows = VisibleMessageRowsOnly
                && tableWideEnough
                && !CGRectIsNull(parentViewport);
            BOOL fullMessageTable = !VisibleMessageRowsOnly && tableWideEnough;
            BOOL directVisibleRows = NO;
            BOOL directSelectedRows = NO;
            BOOL selectedConversationRows = CurrentConversationOnly
                && isTable
                && !CGRectIsNull(elementFrame)
                && elementFrame.size.width >= 180
                && elementFrame.size.width <= 400;
            if (filterMessageRows) {
                id visibleRows = AXAttribute(element, kAXVisibleRowsAttribute);
                if ([visibleRows isKindOfClass:[NSArray class]] && [visibleRows count] > 0) {
                    children = visibleRows;
                    directVisibleRows = YES;
                }
            }
            if (selectedConversationRows) {
                id selectedRows = AXAttribute(element, kAXSelectedRowsAttribute);
                if ([selectedRows isKindOfClass:[NSArray class]] && [selectedRows count] > 0) {
                    children = selectedRows;
                    directSelectedRows = YES;
                } else {
                    NSMutableArray *selectedChildren = [NSMutableArray array];
                    for (id childObject in children) {
                        AXUIElementRef child = (__bridge AXUIElementRef)childObject;
                        id selected = AXAttribute(child, kAXSelectedAttribute);
                        if ([selected isKindOfClass:[NSNumber class]] && [selected boolValue]) {
                            [selectedChildren addObject:childObject];
                        }
                    }
                    if (selectedChildren.count > 0) {
                        children = selectedChildren;
                        directSelectedRows = YES;
                    }
                }
            }
            NSInteger count = (filterMessageRows || fullMessageTable || directSelectedRows)
                ? (NSInteger)[children count]
                : MIN((NSInteger)[children count], maxChildren);
            for (NSInteger index = 0; index < count; index++) {
                AXUIElementRef child = (__bridge AXUIElementRef)children[index];
                if (filterMessageRows && !directVisibleRows) {
                    NSString *childRole = AXString(child, kAXRoleAttribute);
                    if ([childRole isEqualToString:(__bridge NSString *)kAXRowRole]) {
                        NSDictionary *p = AXPointValue(AXAttribute(child, kAXPositionAttribute));
                        NSDictionary *s = AXSizeValue(AXAttribute(child, kAXSizeAttribute));
                        CGRect rowFrame = (p && s)
                            ? CGRectMake([p[@"x"] doubleValue], [p[@"y"] doubleValue],
                                         [s[@"width"] doubleValue], [s[@"height"] doubleValue])
                            : CGRectNull;
                        CGFloat viewportTop = parentViewport.origin.y;
                        CGFloat viewportBottom = viewportTop + parentViewport.size.height;
                        CGFloat rowTop = rowFrame.origin.y;
                        CGFloat rowBottom = rowTop + rowFrame.size.height;
                        if (CGRectIsNull(rowFrame) || rowBottom < viewportTop || rowTop > viewportBottom) {
                            continue;
                        }
                    }
                }
                NSMutableDictionary *dumpedChild = [DumpElement(
                    child, depth + 1, maxDepth, maxChildren, childViewport
                ) mutableCopy];
                NSNumber *sourceIndex = (directVisibleRows || directSelectedRows)
                    ? AXChildIndex(element, child)
                    : @(index);
                if (sourceIndex) dumpedChild[@"source_index"] = sourceIndex;
                [dumpedChildren addObject:dumpedChild];
            }
        }
    }
    node[@"children"] = dumpedChildren;
    return node;
}

static AXUIElementRef LargestWindow(AXUIElementRef appElement) {
    id windows = AXAttribute(appElement, kAXWindowsAttribute);
    if (![windows isKindOfClass:[NSArray class]]) return NULL;
    AXUIElementRef largest = NULL;
    CGFloat largestArea = 0;
    for (id windowObject in windows) {
        AXUIElementRef window = (__bridge AXUIElementRef)windowObject;
        id rawSize = AXAttribute(window, kAXSizeAttribute);
        CGSize size = CGSizeZero;
        if (rawSize && CFGetTypeID((__bridge CFTypeRef)rawSize) == AXValueGetTypeID()
            && AXValueGetValue((__bridge AXValueRef)rawSize, kAXValueCGSizeType, &size)) {
            CGFloat area = size.width * size.height;
            if (area > largestArea) {
                largestArea = area;
                largest = window;
            }
        }
    }
    return largest;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSInteger maxDepth = 12;
        NSInteger maxChildren = 300;
        NSMutableArray<NSString *> *names = [NSMutableArray array];
        for (NSInteger index = 1; index < argc; index++) {
            NSString *argument = [NSString stringWithUTF8String:argv[index]];
            if ([argument isEqualToString:@"--max-depth"] && index + 1 < argc) {
                maxDepth = [[NSString stringWithUTF8String:argv[++index]] integerValue];
            } else if ([argument isEqualToString:@"--max-children"] && index + 1 < argc) {
                maxChildren = [[NSString stringWithUTF8String:argv[++index]] integerValue];
            } else if ([argument isEqualToString:@"--visible-message-rows-only"]) {
                VisibleMessageRowsOnly = YES;
            } else if ([argument isEqualToString:@"--current-conversation-only"]) {
                CurrentConversationOnly = YES;
            } else {
                [names addObject:argument];
            }
        }

        NSRunningApplication *matched = nil;
        // Exact localized-name matching prevents WeChat from being mistaken for WeCom.
        for (NSRunningApplication *application in NSWorkspace.sharedWorkspace.runningApplications) {
            NSString *runningName = application.localizedName ?: @"";
            for (NSString *candidate in names) {
                if ([runningName localizedCaseInsensitiveCompare:candidate] == NSOrderedSame) {
                    matched = application;
                    break;
                }
            }
            if (matched) break;
        }
        if (!matched) {
            for (NSRunningApplication *application in NSWorkspace.sharedWorkspace.runningApplications) {
                NSString *runningName = application.localizedName ?: @"";
                for (NSString *candidate in names) {
                    BOOL namesAreSpecific = runningName.length >= 4 && candidate.length >= 4;
                    BOOL contains = [runningName localizedCaseInsensitiveContainsString:candidate]
                        || [candidate localizedCaseInsensitiveContainsString:runningName];
                    if (namesAreSpecific && contains) {
                        matched = application;
                        break;
                    }
                }
                if (matched) break;
            }
        }

        BOOL trusted = AXIsProcessTrusted();
        NSMutableDictionary *output = [@{ @"trusted": @(trusted) } mutableCopy];
        if (matched) {
            output[@"application"] = matched.localizedName ?: @"";
            output[@"pid"] = @(matched.processIdentifier);
        }
        if (!trusted) {
            output[@"error"] = @"Accessibility permission is not granted";
        } else if (!matched) {
            output[@"error"] = @"WeCom is not running or its localized name did not match";
        } else {
            AXUIElementRef appElement = AXUIElementCreateApplication(matched.processIdentifier);
            AXUIElementRef mainWindow = LargestWindow(appElement);
            output[@"tree"] = DumpElement(mainWindow ?: appElement, 0, maxDepth, maxChildren, CGRectNull);
            CFRelease(appElement);
        }

        NSError *error = nil;
        NSData *data = [NSJSONSerialization dataWithJSONObject:output options:0 error:&error];
        if (!data) {
            fprintf(stderr, "%s\n", error.localizedDescription.UTF8String);
            return 1;
        }
        NSFileHandle *standardOutput = [NSFileHandle fileHandleWithStandardOutput];
        [standardOutput writeData:data];
        [standardOutput writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]];
    }
    return 0;
}
