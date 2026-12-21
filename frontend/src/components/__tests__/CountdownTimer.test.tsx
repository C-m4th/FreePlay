import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CountdownTimer } from "../CountdownTimer";

describe("CountdownTimer", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-23T12:00:00Z"));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders 'Limited time' when endDateIso is null", () => {
    const { unmount } = render(<CountdownTimer endDateIso={null} endDateDisplay="Limited time" />);
    expect(screen.getByText("Limited time")).toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);
    unmount();
  });

  it("ticks every second when under 24h and transitions to 'Ended' at zero", () => {
    render(
      <CountdownTimer
        endDateIso="2026-12-23T12:00:03Z"
        endDateDisplay="December 23, 2026 12:00 UTC"
      />,
    );

    expect(screen.getByText("0h 00m 03s left")).toBeInTheDocument();
    const timeEl = screen.getByTitle("December 23, 2026 12:00 UTC");
    expect(timeEl.tagName).toBe("TIME");
    expect(timeEl).toHaveAttribute("datetime", "2026-12-23T12:00:03Z");

    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(screen.getByText("0h 00m 02s left")).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(screen.getByText("Ended")).toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("ticks every 60s when 24 hours or more remain", () => {
    const { unmount } = render(
      <CountdownTimer
        endDateIso="2026-12-25T18:00:00Z"
        endDateDisplay="December 25, 2026 18:00 UTC"
      />,
    );

    expect(screen.getByText("2d 6h left")).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(30_000);
    });
    expect(screen.getByText("2d 6h left")).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(screen.getByText("2d 5h left")).toBeInTheDocument();

    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("immediately renders 'Ended' for past end dates", () => {
    render(
      <CountdownTimer
        endDateIso="2026-12-22T00:00:00Z"
        endDateDisplay="December 22, 2026 00:00 UTC"
      />,
    );
    expect(screen.getByText("Ended")).toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);
  });
});
