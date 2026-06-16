# Operations

## First machine run

1. Open WeCom and leave its main conversation window visible.
2. Grant Accessibility permission to the app launching WeComCatch:
   **System Settings > Privacy & Security > Accessibility**.
3. Run `make doctor`. Both `accessibility_trusted` and
   `matched_application` must be positive.
4. Run `make inspect` and inspect the generated file under
   `runtime/diagnostics/`.
5. Run `make scan` to create an experimental conversation registry.

Do not treat the first candidate list as complete until repeated scans return
the same identities and list scrolling has been implemented and verified.

## Failure handling

- A missing permission is an environment failure, not a completed empty scan.
- A missing WeCom process is an environment failure, not zero conversations.
- An empty Accessibility tree triggers OCR fallback investigation.
- Duplicate conversation titles are retained as ambiguous records until visual
  or history fingerprints distinguish them.

## Runtime containment

Generated data, native binaries, caches, diagnostics, and future screenshots
all remain inside this project. The tool does not write to user cache folders.

## No-outbound-communication enforcement

- Message-composer bounds are treated as a permanent exclusion zone.
- No text may be entered into the composer, even if the text is not sent.
- Send buttons, call controls, reactions, contact controls, and new-conversation
  controls are prohibited targets.
- `Return`, `Enter`, and send shortcuts are prohibited while WeCom is active.
- Search-field input may only be added after the target field is positively
  identified and the composer exclusion zone is verified.
- Each navigation action must be logged locally with its target role and bounds.

The native navigation helper is deliberately narrow: it can only locate the
guarded conversation sidebar table and press one validated `AXRow`. It exposes
no arbitrary element selector and no keyboard or text-input function.
