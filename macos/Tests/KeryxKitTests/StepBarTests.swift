import Testing
@testable import KeryxKit

/// The Apply footer's one bar: a segment per step, the done ones full, the one under way
/// filling by its own fraction (or moving, without one), the rest empty.
@Suite struct StepBarTests {
    @Test func theStepUnderWayIsTheFirstNotDone() {
        let bar = StepBar([.done, .done, .current, .pending, .pending], fraction: 0.5)
        #expect(bar.segments == [.done, .done, .current(0.5), .pending, .pending])
        #expect(bar.current == 2)
        #expect(bar.position == "Step 3 of 5")
    }

    @Test func withoutAFractionItsSegmentMoves() {
        #expect(StepBar([.current, .pending]).segments == [.current(nil), .pending])
    }

    /// Between two parts of an apply (every step of one done, none of the next begun), the
    /// next is the one under way.
    @Test func betweenPartsTheNextStepIsUnderWay() {
        let bar = StepBar([.done, .done, .pending, .pending])
        #expect(bar.segments == [.done, .done, .current(nil), .pending])
        #expect(bar.position == "Step 3 of 4")
    }

    @Test func aFailedStepIsWhereItStopped() {
        let bar = StepBar([.done, .failed, .pending], fraction: 0.3)
        #expect(bar.segments == [.done, .failed, .pending])
        #expect(bar.current == 1)
    }

    @Test func aFractionIsKeptBetweenNoneAndAll() {
        #expect(StepBar([.current], fraction: 1.7).segments == [.current(1)])
        #expect(StepBar([.current], fraction: -0.2).segments == [.current(0)])
    }

    @Test func everyStepDoneHasNoneUnderWay() {
        let bar = StepBar([.done, .done])
        #expect(bar.segments == [.done, .done])
        #expect(bar.current == nil && bar.position == nil)
    }

    /// One step is no count: "Step 1 of 1" says nothing.
    @Test func aRunOfOneStepSaysNoPosition() {
        #expect(StepBar([.current]).position == nil)
        #expect(StepBar([]).segments.isEmpty)
    }
}
