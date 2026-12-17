import XCTest
@testable import WCGApp

@MainActor
private final class FakeReminderStore: ReminderStore {
    var records: [WorkReminder] = []
    var writes = 0
    func list() -> [WorkReminder] { records }
    func create(_ command: ReminderCommand) -> WorkReminder {
        writes += 1
        let item = WorkReminder(key: command.key, title: command.title, due: nil, completed: false, revision: "one")
        records.append(item)
        return item
    }
    func change(_ command: ReminderCommand) -> WorkReminder {
        writes += 1
        let item = WorkReminder(key: command.key, title: records[0].title, due: nil, completed: true, revision: "two")
        records[0] = item
        return item
    }
}

@MainActor
final class ReminderExecutorTests: XCTestCase {
    func testDuplicateAndConflictingEditsDoNotWrite() async {
        let store = FakeReminderStore()
        let executor = ReminderExecutor(store: store)
        let command = ReminderCommand(action: "create", key: "synthetic", title: "复核资料")
        XCTAssertEqual(executor.run(command).state, "created")
        XCTAssertEqual(executor.run(command).state, "duplicate")
        XCTAssertNotNil(executor.run(ReminderCommand(action: "complete", key: "unowned", revision: "one")).error)
        XCTAssertEqual(executor.run(ReminderCommand(action: "complete", key: "synthetic", revision: "one")).state, "updated")
        XCTAssertNotNil(executor.run(ReminderCommand(action: "reopen", key: "synthetic", revision: "one")).error)
        XCTAssertTrue(executor.run(ReminderCommand(action: "list")).items.first?.completed == true)
        XCTAssertEqual(store.writes, 2)
    }
}
