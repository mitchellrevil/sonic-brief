import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EditableDisplayName } from "@/components/ui/editable-display-name";

afterEach(cleanup);

it("works without a query provider, trims input and locks editing until the caller finishes", async () => {
  let finish!: () => void;
  const onSave = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  render(<EditableDisplayName displayName="Template name" onSave={onSave} />);
  fireEvent.click(
    screen.getByRole("button", { name: "Edit name: Template name" }),
  );
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "  Updated template  " },
  });
  await act(() => {
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
  });
  expect(onSave).toHaveBeenCalledExactlyOnceWith("Updated template");
  expect(screen.getByRole("textbox")).toBeDisabled();
  expect(
    screen.getByRole("button", { name: "Cancel name edit" }),
  ).toBeDisabled();
  fireEvent.keyDown(screen.getByRole("textbox"), { key: "Escape" });
  expect(screen.getByRole("textbox")).toBeInTheDocument();
  await act(() => {
    finish();
  });
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
});

it("handles synchronous caller failure and lets the user cancel without saving", async () => {
  const onSave = vi.fn(() => {
    throw new Error("Save failed");
  });
  render(<EditableDisplayName displayName="Template name" onSave={onSave} />);
  fireEvent.click(
    screen.getByRole("button", { name: "Edit name: Template name" }),
  );
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "Changed" },
  });
  await act(() => {
    fireEvent.click(screen.getByRole("button", { name: "Save name" }));
  });
  expect(screen.getByRole("textbox")).toHaveAttribute("aria-invalid", "true");
  fireEvent.keyDown(screen.getByRole("textbox"), { key: "Escape" });
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  expect(onSave).toHaveBeenCalledOnce();
});
