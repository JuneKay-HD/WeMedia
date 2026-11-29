# Local patches for pinned upstream

## `social-auto-upload-douyin-upload-entry.patch`

Applies to `dreammis/social-auto-upload` commit
`3847fff01f5434a8a32829833163cd6723cabc59`.

Why: the Douyin version_2 upload page only initialises its video parser after
the operator goes through the visible **上传视频** entry. Writing the file
directly into the hidden `input` leaves the page uninitialised and it reports
`上传失败` after a fixed timeout. The patch clicks the visible entry and uses
Playwright's file chooser, with the old direct-input path as fallback.

Apply from `.local/social-auto-upload`:

```powershell
git apply ..\..\scripts\patches\social-auto-upload-douyin-upload-entry.patch
```

v2 adds a 15-second wait for the visible entry to render. The page loads the
hidden `input` before the button, and the old code checked the button only
once at t+2s, then silently fell back to the uninitialised input path.

v3 adds `SAU_BROWSER_CHANNEL` (default `chromium`) to the Douyin login/session
and upload launches. The desktop runner sets it to `msedge`, so the same
storage_state cookies are used in the installed Microsoft Edge instead of
Playwright's bundled Chromium.

v4 stops re-setting the file on the same broken upload component. After a
failure it reopens the upload URL (the automated equivalent of the operator
going back to the previous page), selects the file through the visible entry
again, and re-fills the publish form. It stops after three failures instead of
looping until the process timeout.

v5 fixes the misleading startup log. It used to print `{title}.mp4`, which
looked like the uploaded file was named after the post title. The log now
prints the actual temp file name and the separate publish title.

v6 adds opt-in upload diagnostics (`SAU_NETWORK_DEBUG=1`): failed requests,
upload/VOD HTTP responses, console errors, the page's upload-progress text, and
a full-page screenshot on each failure under `.local/social-auto-upload/logs/`.
Query strings are stripped and token-like values redacted, so upload signatures
and cookies are not logged.

v7 adds `SAU_MANUAL_FILE_SELECT=1`: the script opens visible Edge and waits for
the operator to click the page's **上传视频** entry and choose the printed
`video.mp4` path. This uses the browser's trusted OS file dialog, which manual
testing showed parses successfully, while title/description/tags/declaration/
cover/publish stay automated. After a failed upload the same manual selection
is requested again (up to three attempts).

v8 adds `SAU_RELAX_CSP=1`: the document response's CSP gets `blob:` added to
the existing `script-src` and an explicit `worker-src 'self' blob:`. The page
console repeatedly reports that its blob upload worker violates the CSP
because Douyin omits `worker-src`. This is a narrow relaxation (no
`unsafe-inline`) used together with manual selection while diagnosing the
uploader refusal.

The runner records `SAU_CLI_PATCH=douyin-upload-entry-v8` in publish evidence
when `scripts/run-local-publisher.ps1` starts it.
