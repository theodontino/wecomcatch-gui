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

static CGPoint ElementPoint(AXUIElementRef element) {
    id raw = Attr(element, kAXPositionAttribute);
    CGPoint point = CGPointZero;
    if (raw && CFGetTypeID((__bridge CFTypeRef)raw) == AXValueGetTypeID()) {
        AXValueGetValue((__bridge AXValueRef)raw, kAXValueCGPointType, &point);
    }
    return point;
}

static AXUIElementRef LargestWindow(AXUIElementRef appElement) {
    id windows = Attr(appElement, kAXWindowsAttribute);
    if (![windows isKindOfClass:[NSArray class]]) return NULL;
    AXUIElementRef largest = NULL;
    CGFloat area = 0;
    for (id object in windows) {
        AXUIElementRef window = (__bridge AXUIElementRef)object;
        CGSize size = ElementSize(window);
        if (size.width * size.height > area) { area = size.width * size.height; largest = window; }
    }
    return largest;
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

static void CollectNodes(AXUIElementRef element, NSInteger depth, NSMutableArray *nodes) {
    if (depth > 8) return;
    NSString *role = Role(element);
    BOOL relevant = [role isEqualToString:(__bridge NSString *)kAXStaticTextRole]
        || [role isEqualToString:(__bridge NSString *)kAXTextAreaRole]
        || [role isEqualToString:(__bridge NSString *)kAXButtonRole]
        || [role isEqualToString:(__bridge NSString *)kAXImageRole];
    if (relevant) {
        NSMutableDictionary *node = [@{ @"role": role ?: @"" } mutableCopy];
        id value = Attr(element, kAXValueAttribute);
        id title = Attr(element, kAXTitleAttribute);
        id description = Attr(element, kAXDescriptionAttribute);
        if ([value isKindOfClass:[NSString class]]) node[@"value"] = value;
        if ([title isKindOfClass:[NSString class]]) node[@"title"] = title;
        if ([description isKindOfClass:[NSString class]]) node[@"description"] = description;
        CGPoint point = ElementPoint(element); CGSize size = ElementSize(element);
        node[@"position"] = @{ @"x": @(point.x), @"y": @(point.y) };
        node[@"size"] = @{ @"width": @(size.width), @"height": @(size.height) };
        [nodes addObject:node];
    }
    id children = Attr(element, kAXChildrenAttribute);
    if (![children isKindOfClass:[NSArray class]]) return;
    for (id child in children) CollectNodes((__bridge AXUIElementRef)child, depth + 1, nodes);
}

static NSRunningApplication *FindApplication(NSArray<NSString *> *names) {
    for (NSRunningApplication *app in NSWorkspace.sharedWorkspace.runningApplications) {
        for (NSString *name in names) {
            if ([(app.localizedName ?: @"") localizedCaseInsensitiveCompare:name] == NSOrderedSame) return app;
        }
    }
    return nil;
}

static int Emit(NSDictionary *payload, int code) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:payload options:0 error:nil];
    [[NSFileHandle fileHandleWithStandardOutput] writeData:data];
    return code;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSMutableArray *names = [NSMutableArray array];
        for (NSInteger i = 1; i < argc; i++) [names addObject:[NSString stringWithUTF8String:argv[i]]];
        if (!AXIsProcessTrusted()) return Emit(@{ @"ok": @NO, @"error": @"Accessibility permission missing" }, 2);
        NSRunningApplication *app = FindApplication(names);
        if (!app) return Emit(@{ @"ok": @NO, @"error": @"WeCom not found" }, 2);
        AXUIElementRef appElement = AXUIElementCreateApplication(app.processIdentifier);
        AXUIElementRef window = LargestWindow(appElement);
        NSMutableArray *areas = [NSMutableArray array];
        FindScrollAreas(window ?: appElement, 0, areas);
        AXUIElementRef table = NULL, bar = NULL, targetArea = NULL;
        for (id areaObject in areas) {
            AXUIElementRef area = (__bridge AXUIElementRef)areaObject;
            CGSize areaSize = ElementSize(area);
            if (areaSize.width < 450 || areaSize.height < 250) continue;
            id children = Attr(area, kAXChildrenAttribute);
            for (id childObject in children) {
                AXUIElementRef child = (__bridge AXUIElementRef)childObject;
                NSString *role = Role(child);
                if ([role isEqualToString:(__bridge NSString *)kAXTableRole] && ElementSize(child).width >= 450) table = child;
                if ([role isEqualToString:(__bridge NSString *)kAXScrollBarRole]) bar = child;
            }
            if (table && bar) { targetArea = area; break; }
        }
        if (!targetArea || !table || !bar) {
            CFRelease(appElement);
            return Emit(@{ @"ok": @NO, @"error": @"Message area not found" }, 2);
        }
        id rows = Attr(table, kAXVisibleRowsAttribute);
        if (![rows isKindOfClass:[NSArray class]]) rows = @[];
        NSMutableArray *resultRows = [NSMutableArray array];
        for (id rowObject in rows) {
            AXUIElementRef row = (__bridge AXUIElementRef)rowObject;
            CFTypeRef indexValue = NULL;
            AXUIElementCopyParameterizedAttributeValue(table, CFSTR("AXIndexForChildUIElement"), row, &indexValue);
            NSMutableArray *nodes = [NSMutableArray array];
            CollectNodes(row, 0, nodes);
            NSMutableDictionary *resultRow = [@{ @"nodes": nodes } mutableCopy];
            if (indexValue) resultRow[@"source_index"] = CFBridgingRelease(indexValue);
            [resultRows addObject:resultRow];
        }
        CGSize tableSize = ElementSize(table), viewportSize = ElementSize(targetArea);
        CGPoint tablePoint = ElementPoint(table);
        id scrollValue = Attr(bar, kAXValueAttribute) ?: @0;
        NSDictionary *output = @{
            @"ok": @YES,
            @"table_width": @(tableSize.width),
            @"table_x": @(tablePoint.x),
            @"table_height": @(tableSize.height),
            @"viewport_height": @(viewportSize.height),
            @"scroll_value": scrollValue,
            @"rows": resultRows
        };
        CFRelease(appElement);
        return Emit(output, 0);
    }
}
