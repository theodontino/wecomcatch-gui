#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#import <Foundation/Foundation.h>
#include <math.h>

static id AXAttribute(AXUIElementRef element, CFStringRef name) {
    CFTypeRef value = NULL;
    if (AXUIElementCopyAttributeValue(element, name, &value) != kAXErrorSuccess || value == NULL) {
        return nil;
    }
    return CFBridgingRelease(value);
}

static CGSize AXSize(AXUIElementRef element) {
    id raw = AXAttribute(element, kAXSizeAttribute);
    CGSize size = CGSizeZero;
    if (raw && CFGetTypeID((__bridge CFTypeRef)raw) == AXValueGetTypeID()) {
        AXValueGetValue((__bridge AXValueRef)raw, kAXValueCGSizeType, &size);
    }
    return size;
}

static CGPoint AXPosition(AXUIElementRef element) {
    id raw = AXAttribute(element, kAXPositionAttribute);
    CGPoint point = CGPointZero;
    if (raw && CFGetTypeID((__bridge CFTypeRef)raw) == AXValueGetTypeID()) {
        AXValueGetValue((__bridge AXValueRef)raw, kAXValueCGPointType, &point);
    }
    return point;
}

static NSString *AXRole(AXUIElementRef element) {
    id value = AXAttribute(element, kAXRoleAttribute);
    return [value isKindOfClass:[NSString class]] ? value : nil;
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

static NSString *AXText(AXUIElementRef element) {
    for (id attributeName in @[
        (__bridge NSString *)kAXValueAttribute,
        (__bridge NSString *)kAXTitleAttribute,
        (__bridge NSString *)kAXDescriptionAttribute
    ]) {
        id value = AXAttribute(element, (__bridge CFStringRef)attributeName);
        if ([value isKindOfClass:[NSString class]] && [value length] > 0) return value;
        if ([value isKindOfClass:[NSNumber class]]) return [value stringValue];
    }
    return nil;
}

static NSString *NormalizedText(NSString *value) {
    if (![value isKindOfClass:[NSString class]]) return @"";
    NSArray *parts = [value componentsSeparatedByCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    return [[parts filteredArrayUsingPredicate:[NSPredicate predicateWithBlock:^BOOL(NSString *part, NSDictionary *_) {
        return part.length > 0;
    }]] componentsJoinedByString:@" "];
}

static void CollectTextFields(AXUIElementRef element, NSInteger depth, NSMutableArray *fields) {
    if (depth > 8) return;
    NSString *role = AXRole(element);
    NSString *text = NormalizedText(AXText(element));
    if (text.length > 0 && text.length <= 300) {
        CGPoint point = AXPosition(element);
        CGSize size = AXSize(element);
        [fields addObject:@{
            @"role": role ?: @"",
            @"text": text,
            @"x": @(point.x),
            @"y": @(point.y),
            @"width": @(size.width),
            @"height": @(size.height)
        }];
    }
    id children = AXAttribute(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    for (id childObject in children) {
        CollectTextFields((__bridge AXUIElementRef)childObject, depth + 1, fields);
    }
}

static NSDictionary *ConversationRowSummary(AXUIElementRef row, NSInteger rowIndex) {
    NSMutableArray *fields = [NSMutableArray array];
    CollectTextFields(row, 0, fields);
    [fields sortUsingComparator:^NSComparisonResult(NSDictionary *left, NSDictionary *right) {
        NSComparisonResult y = [left[@"y"] compare:right[@"y"]];
        return y == NSOrderedSame ? [left[@"x"] compare:right[@"x"]] : y;
    }];
    CGPoint point = AXPosition(row);
    CGSize size = AXSize(row);
    id selected = AXAttribute(row, kAXSelectedAttribute);
    return @{
        @"row_index": @(rowIndex),
        @"selected": [selected isKindOfClass:[NSNumber class]] ? selected : @NO,
        @"position": @{ @"x": @(point.x), @"y": @(point.y) },
        @"size": @{ @"width": @(size.width), @"height": @(size.height) },
        @"fields": fields
    };
}

// A scan may revisit the same row while the list is being scrolled. Keep a
// textual identity fingerprint so a same-count reorder cannot silently
// produce a hybrid snapshot. Geometry and selection are intentionally
// excluded because scrolling can change them without changing the chat.
static NSString *ConversationRowFingerprint(NSDictionary *summary) {
    NSMutableArray *parts = [NSMutableArray array];
    for (NSDictionary *field in summary[@"fields"] ?: @[]) {
        NSString *role = field[@"role"] ?: @"";
        NSString *text = field[@"text"] ?: @"";
        if (role.length > 0 && text.length > 0) {
            [parts addObject:[NSString stringWithFormat:@"%@\x1f%@", role, text]];
        }
    }
    return [parts componentsJoinedByString:@"\x1e"];
}

// Some WeCom AX trees expose a non-conversation child at source index 0, which
// makes AXIndexForChildUIElement one-based for actual conversation rows. Keep
// synthetic NSTableView fixtures and other 0-based tables working by deriving
// the offset from the minimum valid row index instead of assuming one base.
static NSInteger ConversationRowIndexOffset(AXUIElementRef table, NSArray *fallbackRows) {
    id indexedRows = AXAttribute(table, kAXRowsAttribute);
    NSArray *rows = [indexedRows isKindOfClass:[NSArray class]] && [(NSArray *)indexedRows count] > 0
        ? indexedRows
        : fallbackRows;
    if (![rows isKindOfClass:[NSArray class]]) return 0;
    NSInteger minimumIndex = NSIntegerMax;
    for (id rowObject in rows) {
        AXUIElementRef row = (__bridge AXUIElementRef)rowObject;
        CGSize size = AXSize(row);
        NSString *role = AXRole(row);
        BOOL validRow = [role isEqualToString:(__bridge NSString *)kAXRowRole]
            && size.width >= 180 && size.width <= 400
            && ((size.height >= 50 && size.height <= 90) || size.height == 0);
        if (!validRow) continue;
        NSNumber *sourceIndex = AXChildIndex(table, row);
        if (!sourceIndex) continue;
        NSInteger index = [sourceIndex integerValue];
        if (index >= 0) minimumIndex = MIN(minimumIndex, index);
    }
    return minimumIndex == NSIntegerMax ? 0 : minimumIndex;
}

static NSInteger ConversationRowIndex(
    AXUIElementRef table,
    AXUIElementRef row,
    NSInteger fallback,
    NSInteger indexOffset
) {
    NSNumber *sourceIndex = AXChildIndex(table, row);
    if (!sourceIndex) return fallback;
    NSInteger normalized = [sourceIndex integerValue] - indexOffset;
    return normalized >= 0 ? normalized : fallback;
}

static NSArray *StaticTexts(NSDictionary *summary) {
    NSMutableArray *texts = [NSMutableArray array];
    for (NSDictionary *field in summary[@"fields"]) {
        if ([field[@"role"] isEqualToString:(__bridge NSString *)kAXStaticTextRole]) {
            [texts addObject:field[@"text"] ?: @""];
        }
    }
    return texts;
}

static BOOL RowHasUnreadBadge(AXUIElementRef row) {
    NSDictionary *summary = ConversationRowSummary(row, NSNotFound);
    NSCharacterSet *nonDigits = [[NSCharacterSet decimalDigitCharacterSet] invertedSet];
    for (NSDictionary *field in summary[@"fields"]) {
        NSString *role = field[@"role"] ?: @"";
        NSString *text = NormalizedText(field[@"text"]);
        if ([role isEqualToString:(__bridge NSString *)kAXButtonRole]
            && text.length > 0
            && [text rangeOfCharacterFromSet:nonDigits].location == NSNotFound) {
            return YES;
        }
    }
    return NO;
}

static AXUIElementRef FindUnreadMenuItem(AXUIElementRef element, NSInteger depth) {
    if (depth > 16) return NULL;
    NSString *role = AXRole(element);
    if ([role isEqualToString:(__bridge NSString *)kAXMenuItemRole]) {
        NSString *title = [NormalizedText(AXText(element)) lowercaseString];
        NSSet *allowedTitles = [NSSet setWithArray:@[
            @"标为未读", @"设为未读", @"mark as unread"
        ]];
        if ([allowedTitles containsObject:title]) return element;
    }
    id children = AXAttribute(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return NULL;
    for (id childObject in children) {
        AXUIElementRef found = FindUnreadMenuItem(
            (__bridge AXUIElementRef)childObject, depth + 1
        );
        if (found) return found;
    }
    return NULL;
}

static BOOL SupportsAction(AXUIElementRef element, CFStringRef action) {
    CFArrayRef actionNames = NULL;
    AXError error = AXUIElementCopyActionNames(element, &actionNames);
    if (error != kAXErrorSuccess || actionNames == NULL) return NO;
    BOOL supported = [(__bridge NSArray *)actionNames containsObject:(__bridge NSString *)action];
    CFRelease(actionNames);
    return supported;
}

static AXUIElementRef FindActionTarget(AXUIElementRef element, CFStringRef action, NSInteger depth) {
    if (depth > 8) return NULL;
    if (SupportsAction(element, action)) return element;
    id children = AXAttribute(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return NULL;
    for (id childObject in children) {
        AXUIElementRef found = FindActionTarget(
            (__bridge AXUIElementRef)childObject, action, depth + 1
        );
        if (found) return found;
    }
    return NULL;
}

static void FindTables(AXUIElementRef element, NSInteger depth, NSMutableArray *tables) {
    if (depth > 14) return;
    if ([AXRole(element) isEqualToString:(__bridge NSString *)kAXTableRole]) {
        [tables addObject:(__bridge id)element];
        return;
    }
    id children = AXAttribute(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    for (id childObject in children) {
        FindTables((__bridge AXUIElementRef)childObject, depth + 1, tables);
    }
}

static NSArray *ConversationRows(AXUIElementRef table) {
    id children = AXAttribute(table, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return @[];
    NSMutableArray *rows = [NSMutableArray array];
    for (id childObject in children) {
        AXUIElementRef child = (__bridge AXUIElementRef)childObject;
        CGSize size = AXSize(child);
        if ([AXRole(child) isEqualToString:(__bridge NSString *)kAXRowRole]
            && size.width >= 180 && size.width <= 400
            && size.height >= 50 && size.height <= 90) {
            [rows addObject:childObject];
        }
    }
    return rows;
}

static NSArray *VisibleConversationRows(AXUIElementRef table) {
    id rows = AXAttribute(table, kAXVisibleRowsAttribute);
    if ([rows isKindOfClass:[NSArray class]] && [rows count] > 0) return rows;
    return ConversationRows(table);
}

static NSArray *StrictVisibleConversationRows(AXUIElementRef table) {
    id rows = AXAttribute(table, kAXVisibleRowsAttribute);
    return [rows isKindOfClass:[NSArray class]] ? rows : @[];
}

static AXUIElementRef FindConversationScrollBar(AXUIElementRef element, NSInteger depth) {
    if (depth > 14) return NULL;
    if ([AXRole(element) isEqualToString:(__bridge NSString *)kAXScrollAreaRole]) {
        CGSize areaSize = AXSize(element);
        if (areaSize.width >= 180 && areaSize.width <= 400 && areaSize.height >= 250) {
            id children = AXAttribute(element, kAXChildrenAttribute);
            if ([children isKindOfClass:[NSArray class]]) {
                BOOL hasConversationTable = NO;
                AXUIElementRef verticalBar = NULL;
                for (id childObject in children) {
                    AXUIElementRef child = (__bridge AXUIElementRef)childObject;
                    CGSize childSize = AXSize(child);
                    NSString *role = AXRole(child);
                    if ([role isEqualToString:(__bridge NSString *)kAXTableRole]
                        && childSize.width >= 180 && childSize.width <= 400) {
                        hasConversationTable = YES;
                    }
                    if ([role isEqualToString:(__bridge NSString *)kAXScrollBarRole]) {
                        NSString *orientation = AXAttribute(child, kAXOrientationAttribute);
                        if ([orientation isEqualToString:(__bridge NSString *)kAXVerticalOrientationValue]) {
                            verticalBar = child;
                        }
                    }
                }
                if (hasConversationTable && verticalBar) return verticalBar;
            }
        }
    }
    id children = AXAttribute(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return NULL;
    for (id childObject in children) {
        AXUIElementRef found = FindConversationScrollBar((__bridge AXUIElementRef)childObject, depth + 1);
        if (found) return found;
    }
    return NULL;
}

static AXUIElementRef RowForGlobalIndex(AXUIElementRef table, NSArray *tableChildren, NSInteger requestedRow) {
    NSInteger indexOffset = ConversationRowIndexOffset(table, tableChildren);
    for (NSInteger index = 0; index < (NSInteger)tableChildren.count; index++) {
        AXUIElementRef child = (__bridge AXUIElementRef)tableChildren[index];
        CGSize size = AXSize(child);
        BOOL validRow = [AXRole(child) isEqualToString:(__bridge NSString *)kAXRowRole]
            && size.width >= 180 && size.width <= 400
            && size.height >= 50 && size.height <= 90;
        if (!validRow) continue;
        if (ConversationRowIndex(table, child, index, indexOffset) == requestedRow) return child;
    }
    NSArray *visibleRows = VisibleConversationRows(table);
    for (NSInteger index = 0; index < (NSInteger)visibleRows.count; index++) {
        AXUIElementRef child = (__bridge AXUIElementRef)visibleRows[index];
        CGSize size = AXSize(child);
        BOOL validRow = [AXRole(child) isEqualToString:(__bridge NSString *)kAXRowRole]
            && size.width >= 180 && size.width <= 400
            && size.height >= 50 && size.height <= 90;
        if (!validRow) continue;
        if (ConversationRowIndex(table, child, index, indexOffset) == requestedRow) return child;
    }
    if (requestedRow >= 0 && requestedRow < (NSInteger)tableChildren.count) {
        AXUIElementRef child = (__bridge AXUIElementRef)tableChildren[requestedRow];
        CGSize size = AXSize(child);
        // 第 3 次 fallback：放宽高度校验，允许 offscreen 行 (height=0) 通过。
        // 选择后企微会自动滚动到该行。
        NSString *role = AXRole(child);
        BOOL validRow = [role isEqualToString:(__bridge NSString *)kAXRowRole]
            && size.width >= 180 && size.width <= 400
            && size.height <= 90;  // 不再要求 height >= 50（允许 0）
        if (validRow) return child;
    }
    return NULL;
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
    id windows = AXAttribute(appElement, kAXWindowsAttribute);
    if (![windows isKindOfClass:[NSArray class]]) return NULL;
    AXUIElementRef largest = NULL;
    CGFloat largestArea = 0;
    for (id windowObject in windows) {
        AXUIElementRef window = (__bridge AXUIElementRef)windowObject;
        CGSize size = AXSize(window);
        CGFloat area = size.width * size.height;
        if (area > largestArea) {
            largestArea = area;
            largest = window;
        }
    }
    return largest;
}

static void FindVerticalScrollBars(AXUIElementRef element, NSInteger depth, NSMutableArray *bars) {
    if (depth > 14) return;
    if ([AXRole(element) isEqualToString:(__bridge NSString *)kAXScrollBarRole]) {
        NSString *orientation = AXAttribute(element, kAXOrientationAttribute);
        CGSize size = AXSize(element);
        if ([orientation isEqualToString:(__bridge NSString *)kAXVerticalOrientationValue]
            && size.height >= 250) {
            [bars addObject:(__bridge id)element];
        }
    }
    id children = AXAttribute(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    for (id childObject in children) {
        FindVerticalScrollBars((__bridge AXUIElementRef)childObject, depth + 1, bars);
    }
}

static AXUIElementRef LeftmostVerticalScrollBar(AXUIElementRef root) {
    NSMutableArray *bars = [NSMutableArray array];
    FindVerticalScrollBars(root, 0, bars);
    AXUIElementRef best = NULL;
    CGFloat bestX = CGFLOAT_MAX;
    for (id barObject in bars) {
        AXUIElementRef bar = (__bridge AXUIElementRef)barObject;
        CGPoint point = AXPosition(bar);
        if (point.x < bestX) {
            bestX = point.x;
            best = bar;
        }
    }
    return best;
}

static int Emit(NSDictionary *payload, int exitCode) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:payload options:NSJSONWritingPrettyPrinted error:nil];
    NSFileHandle *output = [NSFileHandle fileHandleWithStandardOutput];
    [output writeData:data];
    [output writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]];
    return exitCode;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSInteger requestedRow = NSNotFound;
        BOOL listConversations = NO;
        BOOL listVisibleConversations = NO;
        BOOL scanConversations = NO;
        BOOL scrollConversations = NO;
        BOOL getConversationScroll = NO;
        BOOL getWindowSize = NO;
        BOOL setWindowSize = NO;
        BOOL restoreConversationUnread = NO;
        BOOL activateApplication = NO;
        double requestedConversationScroll = -1;
        double requestedWindowWidth = 0;
        double requestedWindowHeight = 0;
        double scanSettleSeconds = 0.08;
        NSInteger scanOverlapRows = 2;
        NSInteger maxConversationRows = 0;
        NSString *expectedTitle = nil;
        NSString *expectedSubtitle = nil;
        NSMutableArray<NSString *> *names = [NSMutableArray array];
        for (NSInteger index = 1; index < argc; index++) {
            NSString *argument = [NSString stringWithUTF8String:argv[index]];
            if ([argument isEqualToString:@"--activate"]) {
                activateApplication = YES;
            } else if ([argument isEqualToString:@"--conversation-row"] && index + 1 < argc) {
                requestedRow = [[NSString stringWithUTF8String:argv[++index]] integerValue];
            } else if ([argument isEqualToString:@"--list-conversations"]) {
                listConversations = YES;
            } else if ([argument isEqualToString:@"--list-visible-conversations"]) {
                listVisibleConversations = YES;
            } else if ([argument isEqualToString:@"--scan-conversations"]) {
                scanConversations = YES;
            } else if ([argument isEqualToString:@"--scan-settle-ms"] && index + 1 < argc) {
                scanSettleSeconds = [[NSString stringWithUTF8String:argv[++index]] doubleValue] / 1000.0;
            } else if ([argument isEqualToString:@"--scan-overlap-rows"] && index + 1 < argc) {
                scanOverlapRows = [[NSString stringWithUTF8String:argv[++index]] integerValue];
            } else if ([argument isEqualToString:@"--max-conversation-rows"] && index + 1 < argc) {
                maxConversationRows = [[NSString stringWithUTF8String:argv[++index]] integerValue];
            } else if ([argument isEqualToString:@"--scroll-conversations"] && index + 1 < argc) {
                scrollConversations = YES;
                requestedConversationScroll = [[NSString stringWithUTF8String:argv[++index]] doubleValue];
            } else if ([argument isEqualToString:@"--get-conversation-scroll"]) {
                getConversationScroll = YES;
            } else if ([argument isEqualToString:@"--get-window-size"]) {
                getWindowSize = YES;
            } else if ([argument isEqualToString:@"--set-window-size"] && index + 2 < argc) {
                setWindowSize = YES;
                requestedWindowWidth = [[NSString stringWithUTF8String:argv[++index]] doubleValue];
                requestedWindowHeight = [[NSString stringWithUTF8String:argv[++index]] doubleValue];
            } else if ([argument isEqualToString:@"--restore-conversation-unread"]) {
                restoreConversationUnread = YES;
            } else if ([argument isEqualToString:@"--expected-title"] && index + 1 < argc) {
                expectedTitle = [NSString stringWithUTF8String:argv[++index]];
            } else if ([argument isEqualToString:@"--expected-subtitle"] && index + 1 < argc) {
                expectedSubtitle = [NSString stringWithUTF8String:argv[++index]];
            } else {
                [names addObject:argument];
            }
        }
        if (!listConversations && !listVisibleConversations && !scanConversations
            && !scrollConversations && !getConversationScroll
            && !getWindowSize && !setWindowSize
            && (requestedRow == NSNotFound || requestedRow < 0)) {
            return Emit(@{ @"ok": @NO, @"error": @"A non-negative conversation row is required" }, 2);
        }
        if (scrollConversations && (requestedConversationScroll < 0 || requestedConversationScroll > 1)) {
            return Emit(@{ @"ok": @NO, @"error": @"Conversation scroll value must be within 0..1" }, 2);
        }
        if (setWindowSize && (requestedWindowWidth < 700 || requestedWindowHeight < 500)) {
            return Emit(@{ @"ok": @NO, @"error": @"Window size is below the safe minimum" }, 2);
        }
        if (scanConversations && (
            scanSettleSeconds < 0.05 || scanSettleSeconds > 0.5
            || scanOverlapRows < 1 || scanOverlapRows > 10
        )) {
            return Emit(@{ @"ok": @NO, @"error": @"Conversation scan tuning is outside safe bounds" }, 2);
        }
        if (maxConversationRows < 0 || maxConversationRows > 250) {
            return Emit(@{ @"ok": @NO, @"error": @"Conversation row limit is outside safe bounds" }, 2);
        }
        if (!AXIsProcessTrusted()) {
            return Emit(@{ @"ok": @NO, @"error": @"Accessibility permission is not granted" }, 2);
        }
        NSRunningApplication *application = FindApplication(names);
        if (!application) return Emit(@{ @"ok": @NO, @"error": @"WeCom was not found" }, 2);

        if (activateApplication) {
            [application unhide];
            [application activateWithOptions:NSApplicationActivateAllWindows];
            [NSThread sleepForTimeInterval:0.12];
        }

        AXUIElementRef appElement = AXUIElementCreateApplication(application.processIdentifier);
        AXUIElementRef mainWindow = LargestWindow(appElement);
        AXUIElementRef root = mainWindow ?: appElement;
        id previousConversationScroll = nil;
        if (getWindowSize || setWindowSize) {
            if (!mainWindow) {
                CFRelease(appElement);
                return Emit(@{ @"ok": @NO, @"error": @"WeCom main window not found" }, 2);
            }
            id minimized = AXAttribute(mainWindow, kAXMinimizedAttribute);
            if ([minimized isKindOfClass:[NSNumber class]] && [minimized boolValue]) {
                CFRelease(appElement);
                return Emit(@{ @"ok": @NO, @"error": @"WeCom main window is minimized" }, 2);
            }
            CGSize previousSize = AXSize(mainWindow);
            if (setWindowSize) {
                CGSize requestedSize = CGSizeMake(requestedWindowWidth, requestedWindowHeight);
                AXValueRef value = AXValueCreate(kAXValueCGSizeType, &requestedSize);
                AXError setResult = AXUIElementSetAttributeValue(
                    mainWindow, kAXSizeAttribute, value
                );
                CFRelease(value);
                if (setResult != kAXErrorSuccess) {
                    CFRelease(appElement);
                    return Emit(@{
                        @"ok": @NO,
                        @"error": @"Setting WeCom window size failed",
                        @"ax_error": @(setResult)
                    }, 1);
                }
                [NSThread sleepForTimeInterval:0.2];
            }
            CGSize currentSize = AXSize(mainWindow);
            CFRelease(appElement);
            return Emit(@{
                @"ok": @YES,
                @"action": setWindowSize ? @"set_window_size" : @"read_window_size",
                @"previous_size": @{
                    @"width": @(previousSize.width), @"height": @(previousSize.height)
                },
                @"current_size": @{
                    @"width": @(currentSize.width), @"height": @(currentSize.height)
                },
                @"communication_action": @NO
            }, 0);
        }
        if (scrollConversations || getConversationScroll) {
            AXUIElementRef scrollBar = FindConversationScrollBar(root, 0);
            if (!scrollBar) scrollBar = LeftmostVerticalScrollBar(root);
            if (!scrollBar) {
                CFRelease(appElement);
                return Emit(@{ @"ok": @NO, @"error": @"Guarded conversation scrollbar not found" }, 2);
            }
            id previous = AXAttribute(scrollBar, kAXValueAttribute) ?: @0;
            previousConversationScroll = previous;
            if (getConversationScroll) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @YES,
                    @"action": @"read_conversation_scroll_position",
                    @"value": previous,
                    @"communication_action": @NO
                }, 0);
            }
            AXError scrollResult = AXUIElementSetAttributeValue(
                scrollBar,
                kAXValueAttribute,
                (__bridge CFTypeRef)@(requestedConversationScroll)
            );
            if (scrollResult != kAXErrorSuccess) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @NO,
                    @"error": @"Setting conversation scrollbar failed",
                    @"ax_error": @(scrollResult)
                }, 1);
            }
            if (!listVisibleConversations) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @YES,
                    @"action": @"scroll_existing_conversation_list",
                    @"previous_value": previous,
                    @"requested_value": @(requestedConversationScroll),
                    @"communication_action": @NO
                }, 0);
            }
            [NSThread sleepForTimeInterval:0.15];
        }
        NSMutableArray *tables = [NSMutableArray array];
        FindTables(appElement, 0, tables);
        AXUIElementRef conversationTable = NULL;
        NSArray *conversationRows = @[];
        for (id tableObject in tables) {
            AXUIElementRef table = (__bridge AXUIElementRef)tableObject;
            CGSize size = AXSize(table);
            NSArray *rows = (listVisibleConversations || scanConversations || maxConversationRows > 0)
                ? StrictVisibleConversationRows(table)
                : ConversationRows(table);
            if (size.width >= 180 && size.width <= 400 && rows.count > conversationRows.count) {
                conversationTable = table;
                conversationRows = rows;
            }
        }
        if (scanConversations) {
            if (!conversationTable) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @NO,
                    @"error": @"Visible conversation table not found; keep the WeCom window open"
                }, 2);
            }
            AXUIElementRef scrollBar = FindConversationScrollBar(root, 0);
            if (!scrollBar) scrollBar = LeftmostVerticalScrollBar(root);
            if (!scrollBar) {
                CFRelease(appElement);
                return Emit(@{ @"ok": @NO, @"error": @"Guarded conversation scrollbar not found" }, 2);
            }
            id previous = AXAttribute(scrollBar, kAXValueAttribute) ?: @0;
            CGSize initialWindowSize = AXSize(mainWindow ?: appElement);
            CGFloat initialTableWidth = AXSize(conversationTable).width;
            id allRows = AXAttribute(conversationTable, kAXRowsAttribute);
            if (![allRows isKindOfClass:[NSArray class]]) {
                allRows = AXAttribute(conversationTable, kAXChildrenAttribute);
            }
            NSUInteger rawTotalRowCount = [allRows isKindOfClass:[NSArray class]]
                ? [allRows count]
                : [StrictVisibleConversationRows(conversationTable) count];
            NSArray *indexRows = [allRows isKindOfClass:[NSArray class]]
                ? allRows
                : StrictVisibleConversationRows(conversationTable);
            NSInteger indexOffset = ConversationRowIndexOffset(conversationTable, indexRows);
            NSUInteger totalRowCount = rawTotalRowCount >= (NSUInteger)indexOffset
                ? rawTotalRowCount - (NSUInteger)indexOffset
                : rawTotalRowCount;
            NSMutableDictionary<NSString *, NSDictionary *> *rowsByIndex = [NSMutableDictionary dictionary];
            NSMutableDictionary<NSString *, NSString *> *fingerprintsByIndex = [NSMutableDictionary dictionary];
            NSInteger rounds = 0;
            NSInteger stableRounds = 0;
            BOOL boundedPrefix = maxConversationRows > 0;
            NSInteger requestedRowLimit = boundedPrefix
                ? MIN((NSInteger)totalRowCount, maxConversationRows)
                : (NSInteger)totalRowCount;
            NSArray *initialVisibleRows = StrictVisibleConversationRows(conversationTable);
            NSInteger visibleRowCount = MAX((NSInteger)initialVisibleRows.count, 1);
            double nextPosition = 1.0;
            if (boundedPrefix && totalRowCount > visibleRowCount
                && requestedRowLimit < (NSInteger)totalRowCount) {
                // Scrollbar 0.0 is top (row 0) and 1.0 is bottom (last row).
                // Start just past requestedRowLimit and sweep upward to 0.0.
                NSInteger startRow = MIN(
                    (NSInteger)totalRowCount - visibleRowCount,
                    requestedRowLimit
                );
                double denominator = MAX((NSInteger)totalRowCount - visibleRowCount, 1);
                nextPosition = MIN(1.0, MAX(0.0, (double)startRow / denominator));
            }
            NSString *scanError = nil;
            while (rounds < 500) {
                AXError scrollResult = AXUIElementSetAttributeValue(
                    scrollBar, kAXValueAttribute, (__bridge CFTypeRef)@(nextPosition)
                );
                if (scrollResult != kAXErrorSuccess) {
                    scanError = @"Setting conversation scrollbar failed during scan";
                    break;
                }
                [NSThread sleepForTimeInterval:scanSettleSeconds];
                CGSize currentWindowSize = AXSize(mainWindow ?: appElement);
                CGFloat currentTableWidth = AXSize(conversationTable).width;
                if (fabs(currentWindowSize.width - initialWindowSize.width) > 2.0
                    || fabs(currentWindowSize.height - initialWindowSize.height) > 2.0) {
                    scanError = @"WeCom window size changed during full sidebar scan";
                    break;
                }
                if (fabs(currentTableWidth - initialTableWidth) > 2.0) {
                    scanError = @"WeCom sidebar width changed during full sidebar scan";
                    break;
                }
                if (boundedPrefix) {
                    id liveRows = AXAttribute(conversationTable, kAXRowsAttribute);
                    if (![liveRows isKindOfClass:[NSArray class]]) {
                        liveRows = AXAttribute(conversationTable, kAXChildrenAttribute);
                    }
                    if ([liveRows isKindOfClass:[NSArray class]]
                        && ([liveRows count] < (NSUInteger)indexOffset
                            || [liveRows count] - (NSUInteger)indexOffset != totalRowCount)) {
                        scanError = @"Conversation row count changed during bounded sidebar scan";
                        break;
                    }
                }
                NSArray *visibleRows = StrictVisibleConversationRows(conversationTable);
                if (visibleRows.count == 0) {
                    scanError = @"Visible conversation rows disappeared during full sidebar scan";
                    break;
                }
                NSInteger newRows = 0;
                for (NSInteger index = 0; index < (NSInteger)visibleRows.count; index++) {
                    AXUIElementRef row = (__bridge AXUIElementRef)visibleRows[index];
                    CGSize size = AXSize(row);
                    BOOL validRow = [AXRole(row) isEqualToString:(__bridge NSString *)kAXRowRole]
                        && size.width >= 180 && size.width <= 400
                        && size.height >= 50 && size.height <= 90;
                    if (!validRow) continue;
                    NSInteger rowIndex = ConversationRowIndex(
                        conversationTable, row, index, indexOffset
                    );
                    if (boundedPrefix && (rowIndex < 0 || rowIndex >= requestedRowLimit)) continue;
                    NSString *key = [NSString stringWithFormat:@"%ld", (long)rowIndex];
                    NSDictionary *summary = ConversationRowSummary(row, rowIndex);
                    NSString *fingerprint = ConversationRowFingerprint(summary);
                    NSString *previousFingerprint = fingerprintsByIndex[key];
                    if (previousFingerprint && ![previousFingerprint isEqualToString:fingerprint]) {
                        scanError = @"Conversation row identity changed during sidebar scan";
                        break;
                    }
                    if (!rowsByIndex[key]) newRows += 1;
                    rowsByIndex[key] = summary;
                    fingerprintsByIndex[key] = fingerprint;
                }
                if (scanError) break;
                double currentPosition = [AXAttribute(scrollBar, kAXValueAttribute) doubleValue];
                if (newRows > 0) {
                    stableRounds = 0;
                } else if (currentPosition <= 0.02) {
                    stableRounds += 1;
                } else {
                    stableRounds = 0;
                }
                rounds += 1;
                if (stableRounds >= 3 && rounds > 3) break;
                NSInteger advancingRows = MAX((NSInteger)visibleRows.count - scanOverlapRows, 1);
                double denominator = MAX((NSInteger)totalRowCount - (NSInteger)visibleRows.count, 1);
                double scrollStep = MIN(0.06, MAX(0.002, advancingRows / denominator));
                nextPosition = MAX(0.0, currentPosition - scrollStep);
            }
            AXUIElementSetAttributeValue(
                scrollBar, kAXValueAttribute, (__bridge CFTypeRef)previous
            );
            if (scanError) {
                CFRelease(appElement);
                return Emit(@{ @"ok": @NO, @"error": scanError }, 2);
            }
            NSArray *sortedKeys = [[rowsByIndex allKeys] sortedArrayUsingComparator:^NSComparisonResult(
                NSString *left, NSString *right
            ) {
                NSInteger leftValue = [left integerValue];
                NSInteger rightValue = [right integerValue];
                if (leftValue < rightValue) return NSOrderedAscending;
                if (leftValue > rightValue) return NSOrderedDescending;
                return NSOrderedSame;
            }];
            NSMutableArray *summaries = [NSMutableArray arrayWithCapacity:sortedKeys.count];
            for (NSString *key in sortedKeys) [summaries addObject:rowsByIndex[key]];
            BOOL coverageComplete = YES;
            for (NSInteger index = 0; index < requestedRowLimit; index++) {
                if (!rowsByIndex[[NSString stringWithFormat:@"%ld", (long)index]]) {
                    coverageComplete = NO;
                    break;
                }
            }
            NSInteger coverageStart = sortedKeys.count ? [sortedKeys.firstObject integerValue] : -1;
            NSInteger coverageEnd = sortedKeys.count ? [sortedKeys.lastObject integerValue] : -1;
            CFRelease(appElement);
            return Emit(@{
                @"ok": @YES,
                @"action": @"scan_visible_conversations",
                @"rows": summaries,
                @"rounds": @(rounds),
                @"total_row_count": @(totalRowCount),
                @"previous_scroll_value": previous,
                @"window_size": @{
                    @"width": @(initialWindowSize.width), @"height": @(initialWindowSize.height)
                },
                @"conversation_table_width": @(initialTableWidth),
                @"settle_ms": @(scanSettleSeconds * 1000.0),
                @"overlap_rows": @(scanOverlapRows),
                @"scope": boundedPrefix ? @"prefix" : @"full",
                @"requested_row_limit": @(boundedPrefix ? requestedRowLimit : 0),
                @"observed_row_count": @(rowsByIndex.count),
                @"coverage_start": @(coverageStart),
                @"coverage_end": @(coverageEnd),
                @"coverage_complete": @(coverageComplete),
                @"communication_action": @NO
            }, 0);
        }
        if (listConversations || listVisibleConversations) {
            if (!conversationTable) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @NO,
                    @"error": @"Visible conversation table not found; keep the WeCom window open"
                }, 2);
            }
            NSMutableArray *summaries = [NSMutableArray array];
            NSArray *visibleRows = StrictVisibleConversationRows(conversationTable);
            id allRows = conversationTable
                ? AXAttribute(conversationTable, kAXRowsAttribute)
                : nil;
            if (![allRows isKindOfClass:[NSArray class]]) {
                allRows = conversationTable
                    ? AXAttribute(conversationTable, kAXChildrenAttribute)
                    : nil;
            }
            NSUInteger rawTotalRowCount = [allRows isKindOfClass:[NSArray class]]
                ? [allRows count]
                : [visibleRows count];
            NSArray *indexRows = [allRows isKindOfClass:[NSArray class]] ? allRows : visibleRows;
            NSInteger indexOffset = ConversationRowIndexOffset(conversationTable, indexRows);
            NSUInteger totalRowCount = rawTotalRowCount >= (NSUInteger)indexOffset
                ? rawTotalRowCount - (NSUInteger)indexOffset
                : rawTotalRowCount;
            NSArray *rowsToSummarize = listVisibleConversations ? visibleRows : allRows;
            NSInteger rowLimit = (NSInteger)rowsToSummarize.count;
            if (maxConversationRows > 0) {
                NSInteger rawLimit = maxConversationRows
                    + (listVisibleConversations ? 0 : indexOffset);
                rowLimit = MIN(rowLimit, rawLimit);
            }
            for (NSInteger index = 0; index < rowLimit; index++) {
                AXUIElementRef row = (__bridge AXUIElementRef)rowsToSummarize[index];
                CGSize size = AXSize(row);
                BOOL validRow = [AXRole(row) isEqualToString:(__bridge NSString *)kAXRowRole]
                    && size.width >= 180 && size.width <= 400
                    && size.height >= 50 && size.height <= 90;
                if (validRow) {
                    NSInteger rowIndex = ConversationRowIndex(
                        conversationTable,
                        row,
                        listVisibleConversations ? index : MAX(index - indexOffset, 0),
                        indexOffset
                    );
                    [summaries addObject:ConversationRowSummary(row, rowIndex)];
                }
            }
            AXUIElementRef scrollBar = FindConversationScrollBar(root, 0);
            if (!scrollBar) scrollBar = LeftmostVerticalScrollBar(root);
            id currentScroll = scrollBar ? AXAttribute(scrollBar, kAXValueAttribute) : nil;
            NSMutableDictionary *payload = [@{
                @"ok": @YES,
                @"action": listVisibleConversations
                    ? @"list_visible_conversations"
                    : @"list_existing_conversations",
                @"rows": summaries,
                @"total_row_count": @(totalRowCount),
                @"row_limit": @(maxConversationRows > 0 ? maxConversationRows : totalRowCount),
                @"window_size": @{
                    @"width": @(AXSize(mainWindow ?: appElement).width),
                    @"height": @(AXSize(mainWindow ?: appElement).height)
                },
                @"conversation_table_width": @(AXSize(conversationTable).width),
                @"communication_action": @NO
            } mutableCopy];
            if (currentScroll) payload[@"scroll_value"] = currentScroll;
            if (previousConversationScroll) {
                payload[@"previous_scroll_value"] = previousConversationScroll;
            }
            CFRelease(appElement);
            return Emit(payload, 0);
        }
        id rawChildren = conversationTable ? AXAttribute(conversationTable, kAXChildrenAttribute) : nil;
        NSArray *tableChildren = [rawChildren isKindOfClass:[NSArray class]] ? rawChildren : @[];
        AXUIElementRef row = conversationTable
            ? RowForGlobalIndex(conversationTable, tableChildren, requestedRow)
            : NULL;
        if (!conversationTable || !row) {
            CFRelease(appElement);
            return Emit(@{
                @"ok": @NO,
                @"error": @"Conversation row is outside the guarded table",
                @"available_rows": @(tableChildren.count)
            }, 2);
        }

        CGSize rowSize = AXSize(row);
        BOOL validRow = [AXRole(row) isEqualToString:(__bridge NSString *)kAXRowRole]
            && rowSize.width >= 180 && rowSize.width <= 400
            && ((rowSize.height >= 50 && rowSize.height <= 90) || rowSize.height == 0);
        if (!validRow) {
            CFRelease(appElement);
            return Emit(@{ @"ok": @NO, @"error": @"Requested row is not a conversation item" }, 2);
        }
        NSDictionary *summary = ConversationRowSummary(row, requestedRow);
        NSArray *staticTexts = StaticTexts(summary);
        NSString *actualTitle = staticTexts.count > 0 ? staticTexts[0] : @"";
        if (expectedTitle && ![[NormalizedText(actualTitle) lowercaseString]
            isEqualToString:[NormalizedText(expectedTitle) lowercaseString]]) {
            if (restoreConversationUnread) {
                for (id candidateObject in VisibleConversationRows(conversationTable)) {
                    AXUIElementRef candidate = (__bridge AXUIElementRef)candidateObject;
                    id selected = AXAttribute(candidate, kAXSelectedAttribute);
                    if (![selected isKindOfClass:[NSNumber class]] || ![selected boolValue]) continue;
                    NSDictionary *candidateSummary = ConversationRowSummary(candidate, requestedRow);
                    NSArray *candidateTexts = StaticTexts(candidateSummary);
                    NSString *candidateTitle = candidateTexts.count > 0 ? candidateTexts[0] : @"";
                    if ([[NormalizedText(candidateTitle) lowercaseString]
                        isEqualToString:[NormalizedText(expectedTitle) lowercaseString]]) {
                        row = candidate;
                        summary = candidateSummary;
                        staticTexts = candidateTexts;
                        actualTitle = candidateTitle;
                        break;
                    }
                }
            }
        }
        if (expectedTitle && ![[NormalizedText(actualTitle) lowercaseString]
            isEqualToString:[NormalizedText(expectedTitle) lowercaseString]]) {
            CFRelease(appElement);
            return Emit(@{
                @"ok": @NO,
                @"code": restoreConversationUnread
                    ? @"restore_unread_row_changed"
                    : @"conversation_row_changed",
                @"error": @"Conversation row changed before selection",
                @"expected_title": expectedTitle,
                @"actual_title": actualTitle,
                @"conversation_row": @(requestedRow)
            }, 3);
        }
        if (expectedSubtitle && expectedSubtitle.length > 0) {
            BOOL subtitleFound = NO;
            NSString *normalizedExpectedSubtitle = [NormalizedText(expectedSubtitle) lowercaseString];
            for (NSString *text in staticTexts) {
                if ([[NormalizedText(text) lowercaseString] isEqualToString:normalizedExpectedSubtitle]) {
                    subtitleFound = YES;
                    break;
                }
            }
            if (!subtitleFound) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @NO,
                    @"code": restoreConversationUnread
                        ? @"restore_unread_row_changed"
                        : @"conversation_preview_changed",
                    @"error": @"Conversation preview changed before selection",
                    @"expected_subtitle": expectedSubtitle,
                    @"conversation_row": @(requestedRow)
                }, 3);
            }
        }
        if (restoreConversationUnread) {
            if (RowHasUnreadBadge(row)) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @YES,
                    @"action": @"restore_conversation_unread",
                    @"already_unread": @YES,
                    @"restored": @NO,
                    @"authorization_version": @"restore-unread-v1",
                    @"communication_action": @NO
                }, 0);
            }
            AXUIElementRef menuTarget = FindActionTarget(row, kAXShowMenuAction, 0);
            if (!menuTarget && SupportsAction(conversationTable, kAXShowMenuAction)) {
                menuTarget = conversationTable;
            }
            AXError showResult = menuTarget
                ? AXUIElementPerformAction(menuTarget, kAXShowMenuAction)
                : kAXErrorActionUnsupported;
            if (showResult != kAXErrorSuccess) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @NO,
                    @"code": @"restore_unread_menu_unavailable",
                    @"error": @"Conversation unread menu is unavailable"
                }, 2);
            }
            AXUIElementRef menuItem = NULL;
            for (NSInteger attempt = 0; attempt < 20 && !menuItem; attempt++) {
                [NSThread sleepForTimeInterval:0.05];
                menuItem = FindUnreadMenuItem(appElement, 0);
            }
            if (!menuItem) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @NO,
                    @"code": @"restore_unread_action_unavailable",
                    @"error": @"Exact mark-as-unread action was not found"
                }, 2);
            }
            AXError pressResult = AXUIElementPerformAction(menuItem, kAXPressAction);
            if (pressResult != kAXErrorSuccess) {
                CFRelease(appElement);
                return Emit(@{
                    @"ok": @NO,
                    @"code": @"restore_unread_action_failed",
                    @"error": @"Mark-as-unread action failed"
                }, 2);
            }
            BOOL restored = NO;
            for (NSInteger attempt = 0; attempt < 20 && !restored; attempt++) {
                [NSThread sleepForTimeInterval:0.05];
                restored = RowHasUnreadBadge(row);
            }
            CFRelease(appElement);
            if (!restored) {
                return Emit(@{
                    @"ok": @NO,
                    @"code": @"restore_unread_verification_failed",
                    @"error": @"Unread marker did not appear after the action"
                }, 2);
            }
            return Emit(@{
                @"ok": @YES,
                @"action": @"restore_conversation_unread",
                @"already_unread": @NO,
                @"restored": @YES,
                @"authorization_version": @"restore-unread-v1",
                @"communication_action": @NO
            }, 0);
        }
        AXError result = AXUIElementSetAttributeValue(row, kAXSelectedAttribute, kCFBooleanTrue);
        CFRelease(appElement);
        if (result != kAXErrorSuccess) {
            return Emit(@{ @"ok": @NO, @"error": @"Setting AXSelected failed", @"ax_error": @(result) }, 1);
        }
        return Emit(@{
            @"ok": @YES,
            @"action": @"select_existing_conversation",
            @"mechanism": @"AXSelected=true",
            @"conversation_row": @(requestedRow),
            @"communication_action": @NO
        }, 0);
    }
}
