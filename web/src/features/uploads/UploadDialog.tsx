import { useMutation } from "@tanstack/react-query";
import { type FormEvent, useRef, useState } from "react";
import { control, cx, navRow, navWords } from "@/shared/lib/classes";
import { Icon } from "@/shared/ui/icons";
import { uploadDocuments } from "./api";
import { useUploads } from "./store";

// The API is the authority (MAX_UPLOAD_FILES_PER_REQUEST, app/core/config.py): this only fails a too-large pick before the round trip.
const MAX_FILES = 5;
const tooMany = `pick at most ${MAX_FILES} files per upload`;

/**
 * Builds the knowledge base: a button, and the dialog it opens. It belongs to no conversation, and is unrelated to attaching an image to
 * a message. The dialog stays in the page while closed, so a picked file and the progress are there on the next look.
 */
export function UploadDialog() {
  const { lines, fail, track } = useUploads();
  const [topic, setTopic] = useState("");
  // Failures that were already on screen when the dialog was last closed.
  const [seen, setSeen] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const upload = useMutation({
    mutationFn: (files: File[]) => uploadDocuments(files, topic.trim()),
    onSuccess: (results) => {
      if (input.current) input.current.value = "";
      setTopic("");
      for (const { filename, job_id, error } of results) {
        // A file the API refused has no job to follow, only its own reason.
        if (job_id) void track(filename, job_id);
        else fail(filename, error ?? "upload failed");
      }
    },
    onError: (error, files) => fail(files.map((file) => file.name).join(", "), error.message),
  });

  const pick = () => {
    const count = input.current?.files?.length ?? 0;
    if (count > MAX_FILES) {
      fail(`${count} files selected`, tooMany);
      if (input.current) input.current.value = "";
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const files = [...(input.current?.files ?? [])];
    if (files.length === 0) return;
    if (files.length > MAX_FILES) fail(files.map((file) => file.name).join(", "), tooMany);
    else upload.mutate(files);
  };

  const running = lines.filter((line) => line.state === "running").length;
  const failed = lines.filter((line) => line.state === "error").length;

  return (
    <>
      {/* Closing the dialog stops nothing, so the button says what is still going on, or what went wrong since. */}
      <button type="button" id="documentsButton" className={navRow} title="Upload documents to the knowledge base" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>
        <Icon name="upload" label="" className="size-4" />
        <span className={navWords}>
          Upload documents
          {running > 0 && <span className="text-muted"> · {running} processing</span>}
          {running === 0 && failed > seen && <span className="text-danger"> · {failed - seen} failed</span>}
        </span>
        {/* Folded to its icon the words are not on screen: a dot says there is something to look at. */}
        {(running > 0 || failed > seen) && <span aria-hidden="true" className={cx("absolute top-1 right-2 hidden size-2 rounded-full desk:group-data-folded/nav:block", running > 0 ? "bg-accent" : "bg-danger")} />}
      </button>
      {/* No display class here: it would show a closed dialog. */}
      <dialog
        id="uploadPanel"
        ref={dialog}
        aria-labelledby="uploadTitle"
        className="m-auto w-[min(30rem,calc(100vw-2rem))] rounded-xl border border-line bg-elevated p-4 text-sm text-ink shadow-card backdrop:bg-scrim"
        onClose={() => setSeen(failed)}
      >
        <div className="flex items-center justify-between gap-3">
          <h2 id="uploadTitle" className="font-semibold" title={`PDF, Word, Markdown or text, up to ${MAX_FILES} at a time, into the knowledge base`}>
            Upload documents
          </h2>
          <button type="button" className="cursor-pointer px-1 text-muted hover:text-ink" aria-label="Close" onClick={() => dialog.current?.close()}>
            ✕
          </button>
        </div>
        <form id="uploadForm" className="mt-3 flex flex-wrap gap-2" onSubmit={submit}>
          <input id="uploadFiles" ref={input} className="basis-full text-ink-2 file:mr-2 file:cursor-pointer file:rounded-lg file:border file:border-line file:bg-surface file:px-2.5 file:py-1.5 file:text-ink hover:file:bg-surface-hover" type="file" accept=".pdf,.docx,.md,.txt" multiple aria-label="Documents" title={`Up to ${MAX_FILES} files per upload`} onChange={pick} />
          <input id="uploadTopic" className={cx(control, "min-w-32 flex-1")} placeholder="Optional topic" aria-label="Topic" value={topic} onChange={(event) => setTopic(event.target.value)} />
          <button type="submit" id="uploadSubmit" className="cursor-pointer rounded-lg bg-accent px-3.5 py-1.5 font-semibold text-accent-contrast enabled:hover:bg-accent-hover disabled:cursor-default disabled:opacity-50" disabled={upload.isPending}>
            Upload
          </button>
        </form>
        <div id="uploadStatus" className="relative mt-3 flex max-h-[40vh] flex-col gap-1 overflow-y-auto">
          {lines.map((line) => (
            <div key={line.id} className={cx("upload-status-line flex shrink-0 items-center gap-1.5 text-xs", line.state === "done" ? "upload-done text-success" : line.state === "error" ? "upload-error text-danger" : "text-muted")}>
              <span className="flex-1 truncate">{line.name}</span>
              {line.percent !== null && <progress className="h-1.5 w-20 accent-accent" max={100} value={line.percent} />}
              <span>{line.text}</span>
            </div>
          ))}
        </div>
      </dialog>
    </>
  );
}
