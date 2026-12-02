import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HoldToConfirm } from "../components/HoldToConfirm";

describe("HoldToConfirm", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("offers an accessible confirm alternative that authorizes immediately", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirm holdMs={1500} disabled={false} onConfirm={onConfirm} />);
    fireEvent.click(screen.getByText(/Confirm \(accessible\)/));
    expect(onConfirm).toHaveBeenCalledWith("accessible");
  });

  it("does not confirm on a short tap-and-release", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirm holdMs={1500} disabled={false} onConfirm={onConfirm} />);
    const btn = screen.getByLabelText(/Press and hold/);
    fireEvent.pointerDown(btn);
    act(() => { vi.advanceTimersByTime(500); });
    fireEvent.pointerUp(btn);
    act(() => { vi.advanceTimersByTime(2000); });
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("confirms exactly once after a full hold", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirm holdMs={1500} disabled={false} onConfirm={onConfirm} />);
    const btn = screen.getByLabelText(/Press and hold/);
    fireEvent.pointerDown(btn);
    act(() => { vi.advanceTimersByTime(1600); });
    fireEvent.pointerUp(btn);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith("hold");
  });

  it("pointer cancel (e.g. long-press gesture) aborts the hold", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirm holdMs={1500} disabled={false} onConfirm={onConfirm} />);
    const btn = screen.getByLabelText(/Press and hold/);
    fireEvent.pointerDown(btn);
    act(() => { vi.advanceTimersByTime(700); });
    fireEvent.pointerCancel(btn);
    act(() => { vi.advanceTimersByTime(2000); });
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("disables both controls when disabled", () => {
    render(<HoldToConfirm holdMs={1500} disabled onConfirm={vi.fn()} />);
    expect((screen.getByText(/Confirm \(accessible\)/) as HTMLButtonElement).disabled).toBe(true);
  });
});
