import { createRef } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { useForm } from "react-hook-form";
import { expect, it, vi } from "vitest";

import { FileDropzone } from "./FileDropzone";
import type { MediaUploadValues } from "@/shared/schema/audio-upload.schema";
import { Form } from "@/components/ui/form";

const files = [new File(["one"], "one.txt"), new File(["two"], "two.txt")];

function Picker({
  select,
  remove = vi.fn(),
  selected = [],
}: {
  select: (files: Array<File>) => void;
  remove?: (index: number) => void;
  selected?: Array<File>;
}) {
  const form = useForm<MediaUploadValues>({
    defaultValues: { mediaFile: selected[0] },
  });
  return (
    <Form {...form}>
      <FileDropzone
        form={form}
        fileType="document"
        fileInputRef={createRef<HTMLInputElement>()}
        transcriptText=""
        setTranscriptText={vi.fn()}
        showTranscriptInput={false}
        setShowTranscriptInput={vi.fn()}
        handleFilesSelect={select}
        selectedFiles={selected}
        removeSelectedFile={remove}
        handleDrop={vi.fn()}
        handleTranscriptUpload={vi.fn()}
        isWindowDrag={false}
        setIsWindowDrag={vi.fn()}
        resetForm={vi.fn()}
      />
    </Form>
  );
}

it("passes every selected file from the existing picker", () => {
  const select = vi.fn();
  render(<Picker select={select} />);
  const input = screen.getByLabelText("Choose files");
  expect(input).toHaveAttribute("multiple");
  fireEvent.change(input, { target: { files } });
  expect(select).toHaveBeenCalledExactlyOnceWith(files);
});

it("passes every dropped file instead of discarding all but the first", () => {
  const select = vi.fn();
  render(<Picker select={select} />);
  fireEvent.drop(window, { dataTransfer: { files } });
  expect(select).toHaveBeenCalledExactlyOnceWith(files);
});

it("shows one attachment list and removes the selected entry", () => {
  const remove = vi.fn();
  render(<Picker select={vi.fn()} remove={remove} selected={files} />);
  expect(
    screen.getByRole("list", { name: "Selected attachments" }),
  ).toBeInTheDocument();
  expect(screen.getAllByText("one.txt")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Remove two.txt" }));
  expect(remove).toHaveBeenCalledExactlyOnceWith(1);
});
