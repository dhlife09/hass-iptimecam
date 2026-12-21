# Voice upload framing diagnosis

Target: official C200E 1.094 `usr/www/cgi/iux_set.cgi`, SHA256 `d248d136ae17b77d407622f3d94b5393abf0e44c66749955b96b4cf929e1a7c1`.
REA native-export parent: `ev_d67cf01616cf258b96a5bfe3692b84da78358c82986de544a14d466c2bd752f5`.
Native decompiler was not configured. Focused offline MIPS disassembly used pyelftools and Capstone; saved `iux_set.cgi.annotated.asm` and reproducible `inspect_native.py`. Annotations are linear constant hints, not a whole-program dataflow proof.

Observed parser path:

- Text extraction at `0x416fbc`: find boundary line, read the next line (`0x41717c`..`0x417194`), extract field name from that line at `0x417198`..`0x4171ac`, then skip remaining headers to a blank line.
- File extraction at `0x416c5c` follows the same first-header assumption (`0x416e14`..`0x416e68`), then extracts filename and skips remaining headers.
- Voice handler uses field `VoiceFile` at `0x413dbc`, writes `/tmp/voice/%s`, and launches `/sbin/camctrl audio -v` at `0x413ebc`.
- APK multipart source independently puts Content-Disposition first and no Content-Type on text parts. See `apk-voice-findings.md` and its retained REA references.

Current aiohttp FormData serialized Content-Type before Content-Disposition for all four fields, so the camera did not recognize the form fields. Standards-compliant fake-server parsing had masked this difference.

Actual C200 and C200E 1.092 observations on 2026-12-01:

- Prior layout: HTTP 200 with empty body, user reported neither camera produced the test sound.
- App-compatible layout: both returned HTTP 200 body `ok` for a 0.1-second silent PCM request, with no settings changes.
- Corrected audible test sent to both with original settings restored. Human result was requested separately and must not be inferred from the acknowledgement.

Fix: use MultipartWriter with explicit Content-Disposition-first headers, omit text Content-Type, rebuild on the existing single authentication retry, and require literal `ok`. Raw multipart regression asserts wire header order and payload bytes.
