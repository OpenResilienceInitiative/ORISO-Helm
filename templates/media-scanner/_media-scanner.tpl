{{- /*
Shared pieces of the two media check paths (ADR-019, ORISO-Frontend#2976).

  media-scanner     virus scan only (ClamAV). Always the base path.
  media-scanner-ai  ClamAV, then the AI image check, plus a verdict endpoint.
                    Only with mediaScanner.aiCheck.enabled and its gates.

The recipient's client picks the path per room (Admin switch per Träger and
chat type). Both paths are fail-closed; see docs/media-scanner.md.
*/ -}}

{{- /* "true" when the AI path renders. The gates themselves fail the render in
media-scanner-configmap.yaml, which renders whenever the scanner is on. */ -}}
{{- define "oriso.mediaScanner.aiEnabled" -}}
{{- $scanner := .Values.mediaScanner | default dict -}}
{{- if and $scanner.enabled (dig "aiCheck" "enabled" false $scanner) -}}true{{- end -}}
{{- end -}}

{{- /* Where matrix-content-scanner writes each file before it calls the scan
script: <temp_directory>/<server_name>/<media_id>. */ -}}
{{- define "oriso.mediaScanner.tempDirectory" -}}/tmp/mcs{{- end -}}

{{- /* Port of the verdict sidecar on the AI path. */ -}}
{{- define "oriso.mediaScanner.verdictPort" -}}8081{{- end -}}

{{- /* Edge paths of the AI scanner: only the two calls the client makes. The
others (download, thumbnail, scan, scan_encrypted, unsealed or not) would let
anybody who knows a media id send it to the AI provider without a file key.
Anchored, because NGINX matches a regex path as a prefix. */ -}}
{{- define "oriso.mediaScanner.aiEdgePath" -}}
/_media_ai/(_matrix/media_proxy/unstable/(public_key|download_encrypted))$
{{- end -}}

{{- /* matrix-content-scanner config.yaml; identical on both paths. */ -}}
{{- define "oriso.mediaScanner.config" -}}
web:
  host: 0.0.0.0
  port: 8080
scan:
  script: /scripts/scan.py
  temp_directory: {{ include "oriso.mediaScanner.tempDirectory" . }}
  allowed_mimetypes:
    {{- range .Values.mediaScanner.allowedMimeTypes }}
    - {{ . | quote }}
    {{- end }}
result_cache:
  max_size: {{ .Values.mediaScanner.resultCache.maxSize }}
  ttl: {{ .Values.mediaScanner.resultCache.ttl | quote }}
  # 2 = "check could not be performed"; never cache that verdict.
  # 1 (rejected) and 3 (uncertain, AI path only) are verdicts and are cached.
  exit_codes_to_ignore: [2]
download:
  # Media is fetched from Synapse in-cluster, never back through the edge.
  base_homeserver_url: {{ .Values.mediaScanner.matrixApiUrl | quote }}
crypto:
  # Derives the key pair used to decrypt Olm-encrypted POST bodies, i.e. the
  # encrypted-media path where the client forwards its file keys
  # (ORISO-Frontend#1072). Supplied by reference only.
  request_secret_path: /crypto/request-secret
{{- end -}}

{{- /*
scan.py for one path. dict keys: root, ai (bool).
Without ai it is the virus-only script and never mentions the AI check.
*/ -}}
{{- define "oriso.mediaScanner.scanScript" -}}
{{- $root := .root -}}
{{- $ai := .ai -}}
#!/usr/bin/env python3
"""Fail-closed media scan (ADR-019).

Called by matrix-content-scanner with the path of one decrypted file.
Exit 0 releases the file; anything else blocks it.
{{- if $ai }}

AI path: ClamAV first, then the AI image check. The scanner answers every
non-zero exit with the same 403, so this script also records one word per
file under VERDICT_DIR for the verdict sidecar: clean, virus, unsafe,
uncertain or unavailable. "unsafe" and "virus" are final: a later scan may
answer differently or fail, and that must not open the own-risk download.
{{- else }}

Virus-only path: ClamAV, nothing else.
{{- end }}
"""
{{- if $ai }}
import fcntl
import os
import re
{{- end }}
import socket
import struct
{{- if $ai }}
import subprocess
{{- end }}
import sys

CLAMD_HOST = "127.0.0.1"
CLAMD_PORT = {{ $root.Values.mediaScanner.clamavPort }}
CLAMD_TIMEOUT = {{ $root.Values.mediaScanner.clamavTimeoutSeconds }}
CHUNK = 65536

EXIT_CLEAN = 0
EXIT_REJECTED = 1
EXIT_CHECK_FAILED = 2
{{- if $ai }}
EXIT_UNCERTAIN = 3

AI_CHECK = "/scripts/ai-check.py"
AI_CHECK_TIMEOUT = {{ add $root.Values.mediaScanner.aiCheck.timeoutSeconds 10 }}

# matrix-content-scanner writes the file as <MEDIA_ROOT>/<server_name>/<media_id>.
MEDIA_ROOT = "{{ include "oriso.mediaScanner.tempDirectory" $root }}"
VERDICT_DIR = "/verdicts"
# Never replaced by a later scan of the same media id, full size or thumbnail.
# verdict-server.py names the same words.
FINAL_VERDICTS = frozenset(("unsafe", "virus"))
SERVER_NAME = re.compile(r"[A-Za-z0-9._:-]{1,255}")
MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,255}")

MEDIA_PATH = ""


def media_key(path):
    """(server_name, media_id) for <MEDIA_ROOT>/<server_name>/<media_id>, else None."""
    prefix = MEDIA_ROOT + "/"
    if not path.startswith(prefix):
        return None
    parts = path[len(prefix):].split("/")
    if len(parts) != 2:
        return None
    server_name, media_id = parts
    if server_name in (".", "..") or not SERVER_NAME.fullmatch(server_name):
        return None
    if not MEDIA_ID.fullmatch(media_id):
        return None
    return server_name, media_id


def recorded_verdict():
    """The word recorded for this file by an earlier scan, or None."""
    key = media_key(MEDIA_PATH)
    if key is None:
        return None
    try:
        with open(os.path.join(VERDICT_DIR, *key), "r", encoding="ascii", errors="replace") as handle:
            return handle.read(32).strip()
    except OSError:
        return None


def record_verdict(verdict):
    """Record the verdict and return the one that counts.

    That is the given one, unless a final one is already recorded.
    Best effort: a missing verdict only means the client sees 404.
    """
    key = media_key(MEDIA_PATH)
    if key is None:
        print("scan: verdict not recorded (unexpected file path)", file=sys.stderr)
        return verdict
    directory = os.path.join(VERDICT_DIR, key[0])
    target = os.path.join(directory, key[1])
    # The leading dot keeps the half-written file outside the media id
    # pattern, so the sidecar can never serve it.
    temporary = os.path.join(directory, ".%s.%d" % (key[1], os.getpid()))
    try:
        os.makedirs(directory, exist_ok=True)
        # Two scans of one file can end at the same time; without the lock the
        # later one could overwrite a final verdict it has not seen.
        with open(os.path.join(VERDICT_DIR, ".lock"), "w", encoding="ascii") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            earlier = recorded_verdict()
            if earlier in FINAL_VERDICTS:
                return earlier
            with open(temporary, "w", encoding="ascii") as handle:
                handle.write(verdict + "\n")
            os.replace(temporary, target)
    except OSError as error:
        print("scan: verdict not recorded (%s)" % error, file=sys.stderr)
    return verdict
{{- end }}


def finish(code, verdict, message):
    {{- if $ai }}
    counting = record_verdict(verdict)
    if counting != verdict:
        code, message = EXIT_REJECTED, "judged %s before -> block" % counting
    {{- end }}
    print("scan: %s" % message, file=sys.stderr)
    sys.exit(code)


def clamav_verdict(path):
    """Ask clamd over its INSTREAM protocol. Returns the raw reply."""
    with socket.create_connection((CLAMD_HOST, CLAMD_PORT), CLAMD_TIMEOUT) as sock:
        sock.settimeout(CLAMD_TIMEOUT)
        sock.sendall(b"zINSTREAM\0")
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                sock.sendall(struct.pack("!L", len(chunk)) + chunk)
        sock.sendall(struct.pack("!L", 0))
        reply = b""
        while b"\0" not in reply:
            received = sock.recv(4096)
            if not received:
                break
            reply += received
    return reply.replace(b"\0", b"").decode("utf-8", "replace").strip()


def main():
    {{- if $ai }}
    global MEDIA_PATH
    {{- end }}
    if len(sys.argv) < 2 or not sys.argv[1]:
        finish(EXIT_CHECK_FAILED, "unavailable", "no file argument -> block")
    path = sys.argv[1]
    {{- if $ai }}
    MEDIA_PATH = path
    earlier = recorded_verdict()
    if earlier in FINAL_VERDICTS:
        finish(EXIT_REJECTED, earlier, "judged %s before -> block" % earlier)
    {{- end }}

    try:
        with open(path, "rb") as handle:
            if not handle.read(1):
                finish(EXIT_REJECTED, "unavailable", "empty file -> block")
    except OSError as error:
        finish(EXIT_CHECK_FAILED, "unavailable", "unreadable file (%s) -> block" % error)

    # 1) Virus scan via the ClamAV sidecar. Anything other than an explicit
    #    "OK" blocks; an unreachable clamd blocks as a check failure, so a
    #    signature-update outage can never release an unscanned file.
    try:
        reply = clamav_verdict(path)
    except (OSError, socket.timeout) as error:
        finish(EXIT_CHECK_FAILED, "unavailable", "clamd unreachable (%s) -> block" % error)

    if reply.endswith("FOUND"):
        finish(EXIT_REJECTED, "virus", "clamav: %s -> block" % reply)
    if not reply.endswith("OK"):
        finish(EXIT_CHECK_FAILED, "unavailable", "clamav returned %r -> block" % reply)
    {{- if $ai }}

    # 2) AI image check. This path only exists where the AI family is switched
    #    on, which requires a recorded sub-processor agreement. The client
    #    sends only pictures here; anything else comes back as uncertain.
    try:
        result = subprocess.run(
            [sys.executable, AI_CHECK, path],
            capture_output=True,
            text=True,
            timeout=AI_CHECK_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        finish(EXIT_CHECK_FAILED, "unavailable", "ai check timed out -> block")
    if result.returncode != EXIT_CLEAN:
        sys.stderr.write(result.stderr)
        if result.returncode == EXIT_REJECTED:
            finish(EXIT_REJECTED, "unsafe", "ai check rejected the file -> block")
        if result.returncode == EXIT_UNCERTAIN:
            # A real answer, so cacheable, but it must still block.
            finish(EXIT_UNCERTAIN, "uncertain", "ai check is unsure -> block")
        # Anything else, including a negative code from a signal-killed
        # subprocess, is a check that did not happen, and a check that did
        # not happen must never be cached as a verdict (exit 2).
        finish(EXIT_CHECK_FAILED, "unavailable", "ai check did not complete -> block")
    {{- end }}

    finish(EXIT_CLEAN, "clean", "clean -> release")


if __name__ == "__main__":
    main()
{{- end -}}

{{- /* ai-check.py: the single integration point with the vision provider. */ -}}
{{- define "oriso.mediaScanner.aiCheckScript" -}}
#!/usr/bin/env python3
"""Vision check for images, fail-closed.

This file is the single integration point with the external vision
provider. Swapping it for a self-hosted model changes nothing else in the
pipeline.

Only a still JPEG, PNG, GIF or WebP is sent. Any other file, an animation
(the model would see one frame of it) and a picture this script can not read
to its end were not judged, so they are UNSURE and never SAFE.

Only the pixels are sent: EXIF (GPS position, camera, time), XMP, comments,
embedded thumbnails and trailing data stay here. The EXIF orientation goes
with them, so the model may see a photo turned on its side.

Exit codes: 0 SAFE, 1 UNSAFE, 3 UNSURE or not judged (cacheable, blocks),
2 the check could not be performed (never cached).
"""
import base64
import json
import struct
import sys
import urllib.error
import urllib.request
import zlib

ENDPOINT = "{{ .Values.mediaScanner.aiCheck.endpoint }}"
MODEL = "{{ .Values.mediaScanner.aiCheck.model }}"
TIMEOUT = {{ .Values.mediaScanner.aiCheck.timeoutSeconds }}
KEY_PATH = "/secrets/api-key"

EXIT_CLEAN = 0
EXIT_REJECTED = 1
EXIT_CHECK_FAILED = 2
EXIT_UNCERTAIN = 3

PROMPT = (
    "Answer with exactly one word: SAFE, UNSAFE or UNSURE. "
    "UNSAFE = nudity, sexual, or otherwise harmful imagery. "
    "UNSURE = you cannot decide between SAFE and UNSAFE with confidence."
)

# What a decoder needs to draw the picture; everything else is dropped.
JPEG_SEGMENTS = frozenset((*range(0xC0, 0xD0), 0xDA, 0xDB, 0xDC, 0xDD, 0xDE, 0xDF))
JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
PNG_CHUNKS = frozenset((b"IHDR", b"PLTE", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"sBIT", b"IDAT", b"IEND"))
# Colour type: (samples per pixel, bit depths the format allows for it).
PNG_FORMATS = {0: (1, (1, 2, 4, 8, 16)), 2: (3, (8, 16)), 3: (1, (1, 2, 4, 8)), 4: (2, (8, 16)), 6: (4, (8, 16))}
# (first column, first row, column step, row step) of each interlacing pass.
PNG_PASSES = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
PNG_MAX_SIZE = 2 ** 30  # unpacked; keeps a "zip bomb" from running for minutes
WEBP_CHUNKS = frozenset((b"VP8X", b"ALPH", b"VP8 ", b"VP8L"))
WEBP_ANIMATED = 0x02
WEBP_ALPHA = 0x10


class NotJudged(Exception):
    """The model can not judge this file, or not all of it."""


def take(data, start, length):
    if start + length > len(data):
        raise NotJudged("the picture is cut off")
    return data[start:start + length]


def jpeg_pixels(data):
    kept = [b"\xff\xd8"]
    position = 2
    frame = scan = False
    while True:
        if take(data, position, 1) != b"\xff":
            raise NotJudged("broken JPEG")
        while take(data, position, 1) == b"\xff":
            position += 1
        marker = data[position]
        position += 1
        if marker == 0xD9:
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        length = struct.unpack("!H", take(data, position, 2))[0]
        segment = take(data, position, length)
        if length < 2:
            raise NotJudged("broken JPEG")
        position += length
        if marker == 0xEE and segment[2:7] == b"Adobe" and length >= 14:
            # Says how the colours are stored; without it some turn negative.
            kept.append(b"\xff\xee\x00\x0e" + segment[2:14])
        elif marker in JPEG_SEGMENTS:
            kept.append(bytes((0xFF, marker)) + segment)
        frame = frame or marker in JPEG_FRAMES
        if marker != 0xDA:
            continue
        scan = True
        # Picture data runs up to the next marker; 0xFF00 is a stuffed byte
        # and 0xFFD0-0xFFD7 are restart markers inside it.
        start = position
        while True:
            position = data.find(b"\xff", position)
            if position < 0:
                raise NotJudged("the picture is cut off")
            following = take(data, position + 1, 1)[0]
            if following != 0 and not 0xD0 <= following <= 0xD7:
                break
            position += 2
        kept.append(data[start:position])
    if not frame or not scan:
        raise NotJudged("JPEG without a picture")
    return b"".join(kept) + b"\xff\xd9"


def png_unpacked_size(header):
    """Bytes the picture data must unpack to, one filter byte per row included."""
    if len(header) != 13:
        raise NotJudged("broken PNG")
    width, height, depth, colour, compression, filtering, interlace = struct.unpack("!LLBBBBB", header)
    samples, depths = PNG_FORMATS.get(colour, (0, ()))
    if not width or not height or depth not in depths or compression or filtering or interlace > 1:
        raise NotJudged("broken PNG")
    size = 0
    for left, top, across, down in PNG_PASSES if interlace else ((0, 0, 1, 1),):
        columns = (width - left + across - 1) // across
        rows = (height - top + down - 1) // down
        if columns > 0 and rows > 0:
            size += rows * (1 + (columns * samples * depth + 7) // 8)
    return size


def check_png_data(header, packed):
    """The picture data must unpack to exactly the size the header names."""
    expected = png_unpacked_size(header)
    if expected > PNG_MAX_SIZE:
        raise NotJudged("PNG too large")
    unpacker = zlib.decompressobj()
    size = 0
    try:
        while not unpacker.eof and size <= expected:
            part = unpacker.decompress(packed, 65536)
            packed = unpacker.unconsumed_tail
            if not part and not packed:
                break
            size += len(part)
    except zlib.error:
        raise NotJudged("broken PNG")
    # Data after the end of the stream is no pixel either.
    if not unpacker.eof or unpacker.unused_data or size != expected:
        raise NotJudged("broken PNG")


def png_pixels(data):
    kept = [data[:8]]
    position = 8
    kinds = set()
    header = b""
    packed = []
    while b"IEND" not in kinds:
        length, kind = struct.unpack("!L4s", take(data, position, 8))
        chunk = take(data, position, length + 12)
        position += length + 12
        if kind == b"acTL":
            raise NotJudged("animated PNG")
        if kind == b"IHDR":
            header = chunk[8:-4]
        elif kind == b"IDAT":
            packed.append(chunk[8:-4])
        kinds.add(kind)
        if kind in PNG_CHUNKS:
            kept.append(chunk)
    if not {b"IHDR", b"IDAT"} <= kinds:
        raise NotJudged("PNG without a picture")
    check_png_data(header, b"".join(packed))
    return b"".join(kept)


def gif_colours(flags):
    return 3 * 2 ** ((flags & 7) + 1) if flags & 0x80 else 0


def gif_blocks_end(data, position):
    while True:
        length = take(data, position, 1)[0]
        take(data, position, length + 1)
        position += length + 1
        if length == 0:
            return position


def gif_pixels(data):
    position = 13 + gif_colours(take(data, 0, 13)[10])
    kept = [take(data, 0, position)]
    frames = 0
    while True:
        start = position
        kind = take(data, position, 1)
        if kind == b"\x3b":
            break
        if kind == b"\x21":
            label = take(data, position, 2)[1]
            position = gif_blocks_end(data, position + 2)
            if label == 0xF9:  # transparency; the rest is text and comments
                kept.append(data[start:position])
        elif kind == b"\x2c":
            frames += 1
            if frames > 1:
                raise NotJudged("animated GIF")
            flags = take(data, position, 10)[9]
            position = gif_blocks_end(data, position + 11 + gif_colours(flags))
            kept.append(data[start:position])
        else:
            raise NotJudged("broken GIF")
    if not frames:
        raise NotJudged("GIF without a picture")
    return b"".join(kept) + b"\x3b"


def webp_pixels(data):
    end = 8 + struct.unpack("<L", take(data, 4, 4))[0]
    take(data, 0, end)
    kept = [b"WEBP"]
    position = 12
    pictures = 0
    while position < end:
        kind, length = struct.unpack("<4sL", take(data, position, 8))
        content = take(data, position + 8, length)
        position += 8 + length + length % 2
        if kind == b"VP8X":
            flags = content[0] if content else 0
            if flags & WEBP_ANIMATED:
                raise NotJudged("animated WebP")
            content = bytes((flags & WEBP_ALPHA,)) + content[1:]
        if kind in (b"ANIM", b"ANMF"):
            raise NotJudged("animated WebP")
        if kind in WEBP_CHUNKS:
            kept.append(kind + struct.pack("<L", len(content)) + content + b"\0" * (len(content) % 2))
        pictures += kind in (b"VP8 ", b"VP8L")
    if pictures != 1:
        raise NotJudged("WebP without a picture")
    body = b"".join(kept)
    return b"RIFF" + struct.pack("<L", len(body)) + body


def picture(data):
    """(mime type, the picture without anything but its pixels)."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", jpeg_pixels(data)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", png_pixels(data)
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", gif_pixels(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", webp_pixels(data)
    raise NotJudged("not a JPEG, PNG, GIF or WebP")


def block(code, message):
    print("ai-check: %s" % message, file=sys.stderr)
    sys.exit(code)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else ""
    if not path:
        block(EXIT_CHECK_FAILED, "no file argument -> block")

    try:
        with open(path, "rb") as handle:
            original = handle.read()
    except OSError as error:
        block(EXIT_CHECK_FAILED, "unreadable file (%s) -> block" % error)

    try:
        mime, payload = picture(original)
    except NotJudged as error:
        block(EXIT_UNCERTAIN, "not judged (%s) -> block" % error)

    try:
        with open(KEY_PATH, "r", encoding="utf-8") as handle:
            api_key = handle.read().strip()
    except OSError:
        api_key = ""
    if not api_key:
        block(EXIT_CHECK_FAILED, "no API key -> block")

    body = json.dumps(
        {
            "model": MODEL,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": PROMPT},
                        {
                            "type": "image_url",
                            "image_url": "data:%s;base64,%s"
                            % (mime, base64.b64encode(payload).decode("ascii")),
                        },
                    ],
                }
            ],
        }
    ).encode("utf-8")

    request = urllib.request.Request(
        ENDPOINT,
        data=body,
        method="POST",
        headers={
            "Authorization": "Bearer %s" % api_key,
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            parsed = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError) as error:
        block(EXIT_CHECK_FAILED, "provider unreachable (%s) -> block" % error)
    except ValueError as error:
        block(EXIT_CHECK_FAILED, "unparseable provider body (%s) -> block" % error)

    try:
        answer = parsed["choices"][0]["message"]["content"].strip().upper()
    except (KeyError, IndexError, TypeError, AttributeError):
        block(EXIT_CHECK_FAILED, "unexpected provider schema -> block")

    # Exact verdicts only. A substring match would release any chatty
    # answer that merely contains the word SAFE ("I CANNOT TELL IF THIS
    # IS SAFE"); the contract is an explicit SAFE, everything else blocks.
    if answer == "UNSAFE":
        block(EXIT_REJECTED, "UNSAFE -> block")
    if answer == "UNSURE":
        block(EXIT_UNCERTAIN, "UNSURE -> block")
    if answer == "SAFE":
        sys.exit(EXIT_CLEAN)
    # Never the text: a chatty answer describes the picture.
    block(EXIT_CHECK_FAILED, "unparseable answer (%d characters) -> block" % len(answer))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Python would exit with 1, which means UNSAFE.
        block(EXIT_CHECK_FAILED, "%s -> block" % type(error).__name__)
{{- end -}}

{{- /* verdict-server.py: read-only verdict endpoint of the AI path. */ -}}
{{- define "oriso.mediaScanner.verdictServerScript" -}}
#!/usr/bin/env python3
"""Read-only verdict endpoint of the AI media path (ADR-019, ORISO-Frontend#2976).

matrix-content-scanner answers 403 MCS_MEDIA_NOT_CLEAN for every blocked
file, so a client cannot tell a virus from unsafe imagery, an unsure model
or a failed check. scan.py writes one word per file to
<directory>/<server_name>/<media_id>; this server answers

  GET /verdict/<server_name>/<media_id>  200 {"verdict": "<word>"}
                                         404 unknown or expired
                                             ("unsafe" and "virus" do not expire)
                                         400 invalid ids
  GET /healthz                           200 {"status": "ok"}

Every other method answers 405. Standard library only. No listing, no
traversal: both ids must match strict patterns before any file is opened.
Entries older than the scanner's result-cache TTL are ignored and pruned,
except "unsafe" and "virus": scan.py reads them back so that a later scan of
the same file can not replace them.
"""
import argparse
import fcntl
import json
import os
import re
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERDICTS = frozenset(("clean", "virus", "unsafe", "uncertain", "unavailable"))
FINAL_VERDICTS = frozenset(("unsafe", "virus"))  # as in scan.py; they do not expire
SERVER_NAME = re.compile(r"[A-Za-z0-9._:-]{1,255}")
MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,255}")
PREFIX = "/verdict/"
# Duration as matrix-content-scanner reads result_cache.ttl: a suffix of
# ms, s, m, h, d, w or y, or a bare number of seconds. The render rejects
# anything else (media-scanner-configmap.yaml).
DURATION = re.compile(r"(\d+)(ms|s|m|h|d|w|y)?")
UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}


def parse_duration(value):
    match = DURATION.fullmatch(str(value).strip())
    if not match:
        raise ValueError("unsupported duration %r" % value)
    amount, unit = int(match.group(1)), match.group(2)
    return amount * UNITS[unit] if unit else float(amount)


def valid_ids(server_name, media_id):
    if server_name in (".", "..") or not SERVER_NAME.fullmatch(server_name):
        return False
    return bool(MEDIA_ID.fullmatch(media_id))


class Store:
    def __init__(self, directory, ttl):
        self.directory = os.path.realpath(directory)
        self.ttl = ttl

    def read(self, server_name, media_id):
        path = os.path.join(self.directory, server_name, media_id)
        if os.path.dirname(os.path.realpath(path)) != os.path.join(self.directory, server_name):
            return None
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return None
        with os.fdopen(descriptor, "rb") as handle:
            status = os.fstat(handle.fileno())
            if not stat.S_ISREG(status.st_mode):
                return None
            word = handle.read(32).decode("ascii", "replace").strip()
        if word not in FINAL_VERDICTS and time.time() - status.st_mtime > self.ttl:
            return None
        return word if word in VERDICTS else None

    def prune(self):
        cutoff = time.time() - self.ttl
        try:
            servers = list(os.scandir(self.directory))
        except OSError:
            return
        for server in servers:
            if not server.is_dir(follow_symlinks=False):
                continue
            try:
                entries = list(os.scandir(server.path))
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.stat(follow_symlinks=False).st_mtime >= cutoff:
                        continue
                    self.remove_expired(server.name, entry.name, cutoff)
                except OSError:
                    pass

    def remove_expired(self, server_name, media_id, cutoff):
        path = os.path.join(self.directory, server_name, media_id)
        # The lock scan.py writes under. Looked at again while holding it: a
        # scan may have recorded a final verdict since the caller saw the old entry.
        with open(os.path.join(self.directory, ".lock"), "w", encoding="ascii") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if os.stat(path, follow_symlinks=False).st_mtime >= cutoff:
                return
            if valid_ids(server_name, media_id) and self.read(server_name, media_id) in FINAL_VERDICTS:
                return
            os.unlink(path)


def handler_for(store):
    class Handler(BaseHTTPRequestHandler):
        server_version = "verdict-server"
        sys_version = ""

        def _send(self, status, body, extra=()):
            payload = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in extra:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/healthz":
                self._send(200, {"status": "ok"})
                return
            if not path.startswith(PREFIX):
                self._send(404, {"error": "not found"})
                return
            parts = path[len(PREFIX):].split("/")
            if len(parts) != 2 or not valid_ids(*parts):
                self._send(400, {"error": "invalid media id"})
                return
            verdict = store.read(*parts)
            if verdict is None:
                self._send(404, {"error": "unknown"})
                return
            self._send(200, {"verdict": verdict})

        def _not_allowed(self):
            self._send(405, {"error": "method not allowed"}, (("Allow", "GET"),))

        do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _not_allowed

        def log_message(self, format, *args):
            # No access log: request paths carry media ids.
            pass

    return Handler


def prune_forever(store, interval):
    while True:
        try:
            store.prune()
        except Exception as error:  # keep serving; the next round retries
            print("verdict-server: prune failed (%s)" % error, file=sys.stderr)
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--ttl", required=True)
    parser.add_argument("--prune-interval", type=float, default=60.0)
    arguments = parser.parse_args()

    if not os.path.isdir(arguments.directory):
        parser.error("verdict directory %s does not exist" % arguments.directory)
    store = Store(arguments.directory, parse_duration(arguments.ttl))
    threading.Thread(target=prune_forever, args=(store, arguments.prune_interval), daemon=True).start()
    # Every interface of the pod: the Service and the probes use its own address.
    server = ThreadingHTTPServer(("0.0.0.0", arguments.port), handler_for(store))
    print("verdict-server: listening on %d" % arguments.port, file=sys.stderr)
    server.serve_forever()


if __name__ == "__main__":
    main()
{{- end -}}

{{- /*
The scanner Deployment of one path. dict keys: root, ai (bool).
*/ -}}
{{- define "oriso.mediaScanner.deployment" -}}
{{- $root := .root -}}
{{- $ai := .ai -}}
{{- $values := $root.Values.mediaScanner -}}
{{- $name := ternary "media-scanner-ai" "media-scanner" $ai -}}
{{- $configMap := ternary "media-scanner-ai-config" "media-scanner-config" $ai -}}
{{- $configTemplate := ternary "/media-scanner/media-scanner-ai-configmap.yaml" "/media-scanner/media-scanner-configmap.yaml" $ai -}}
{{- $verdictPort := include "oriso.mediaScanner.verdictPort" $root | int -}}
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ $name }}
  namespace: {{ $root.Release.Namespace }}
  labels:
    app: {{ $name }}
spec:
  replicas: {{ $values.replicas }}
  selector:
    matchLabels:
      app: {{ $name }}
  template:
    metadata:
      labels:
        app: {{ $name }}
      annotations:
        # Roll the pods when the scan script or the scanner config changes.
        checksum/config: {{ include (print $root.Template.BasePath $configTemplate) $root | sha256sum }}
    spec:
      automountServiceAccountToken: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 1000
        fsGroup: 1000
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: content-scanner
          image: {{ $values.image | quote }}
          imagePullPolicy: {{ include "oriso.imagePullPolicy" $root | quote }}
          # The image's ENTRYPOINT already ends in `-c /data/config.yaml`, and
          # Kubernetes `args` only append to it. argparse opens every `-c` it
          # sees, so the missing /data file crashed the scanner on start and
          # every download failed closed (ORISO-Helm#672). Replace the whole
          # entrypoint instead.
          command: ["python", "-m", "matrix_content_scanner.mcs"]
          args: ["-c", "/config/config.yaml"]
          ports:
            - containerPort: 8080
              protocol: TCP
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop: ["ALL"]
          volumeMounts:
            - name: config
              mountPath: /config
              readOnly: true
            - name: scripts
              mountPath: /scripts
              readOnly: true
            - name: request-secret
              mountPath: /crypto
              readOnly: true
            {{- if $ai }}
            - name: ai-secret
              mountPath: /secrets
              readOnly: true
            - name: verdicts
              mountPath: /verdicts
            {{- end }}
            - name: tmp
              mountPath: {{ include "oriso.mediaScanner.tempDirectory" $root }}
          resources: {{- include "oriso.resources" (dict "root" $root "name" "mediaScanner" "values" $values.resources) | nindent 12 }}
          readinessProbe:
            httpGet:
              path: /_matrix/media_proxy/unstable/public_key
              port: 8080
            initialDelaySeconds: 10
            periodSeconds: 15
          livenessProbe:
            httpGet:
              path: /_matrix/media_proxy/unstable/public_key
              port: 8080
            initialDelaySeconds: 30
            periodSeconds: 30
        - name: clamav
          image: {{ $values.clamavImage | quote }}
          imagePullPolicy: {{ include "oriso.imagePullPolicy" $root | quote }}
          # The image's default /init entrypoint expects to start as root (it
          # creates /run/clamav before dropping privileges) and dies instantly
          # under the pod's non-root user. Non-root deployments must use the
          # image's own clamav user (100:101) with /init-unprivileged instead:
          # https://docs.clamav.net/manual/Installing/Docker.html
          # No volumes on purpose: the signature DB ships in the image under
          # /var/lib/clamav (owned by clamav), and the writable root filesystem
          # covers freshclam updates plus clamd's /tmp socket. An emptyDir over
          # /var/lib/clamav would shadow the baked-in DB and make every pod
          # start depend on egress to database.clamav.net.
          command: {{- include "oriso.clamavCommand" $root | nindent 12 }}
          ports:
            - containerPort: {{ $values.clamavPort }}
              protocol: TCP
          securityContext:
            runAsUser: 100
            runAsGroup: 101
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
          resources: {{- include "oriso.resources" (dict "root" $root "name" "clamav" "values" $values.clamavResources) | nindent 12 }}
          readinessProbe:
            tcpSocket:
              port: {{ $values.clamavPort }}
            # clamd loads its signature database on boot; until it answers, the
            # pod stays out of the service and downloads fail closed at the edge
            # rather than bypassing the scan.
            initialDelaySeconds: 60
            periodSeconds: 20
            failureThreshold: 10
          # /init-unprivileged backgrounds clamd and then idles in `tail -f`,
          # so a dead clamd leaves the container running and the pod NotReady
          # for good (every download blocked). The liveness probe restarts it.
          # clamd opens its port only after the signatures are loaded, so the
          # startup probe gives that up to 10 minutes before liveness applies
          # (1-CPU limit, and freshclam may test-load an update at the same
          # time). A restart backs off (CrashLoopBackOff), so a stuck pod does
          # not hammer the ClamAV CDN.
          startupProbe:
            tcpSocket:
              port: {{ $values.clamavPort }}
            periodSeconds: 10
            failureThreshold: 60
          livenessProbe:
            tcpSocket:
              port: {{ $values.clamavPort }}
            periodSeconds: 20
            timeoutSeconds: 5
            failureThreshold: 6
        {{- if $ai }}
        # Answers GET /verdict/<server_name>/<media_id> from the words scan.py
        # writes, because the scanner's own 403 does not say why a file was
        # blocked. Reuses the pinned scanner image (it ships python3); the
        # script is stdlib-only and comes from the ConfigMap.
        - name: verdict-server
          image: {{ $values.image | quote }}
          imagePullPolicy: {{ include "oriso.imagePullPolicy" $root | quote }}
          command: ["python", "/scripts/verdict-server.py"]
          args:
            - "--directory"
            - "/verdicts"
            - "--port"
            - {{ $verdictPort | quote }}
            - "--ttl"
            - {{ $values.resultCache.ttl | quote }}
          env:
            - name: PYTHONDONTWRITEBYTECODE
              value: "1"
          ports:
            - name: verdict
              containerPort: {{ $verdictPort }}
              protocol: TCP
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop: ["ALL"]
          volumeMounts:
            - name: verdict-script
              mountPath: /scripts
              readOnly: true
            # Writable only to prune entries older than the result-cache TTL
            # (never "unsafe" or "virus"); the HTTP side never writes.
            - name: verdicts
              mountPath: /verdicts
          resources: {{- include "oriso.resources" (dict "root" $root "name" "mediaScannerVerdict" "values" $values.verdictServerResources) | nindent 12 }}
          readinessProbe:
            httpGet:
              path: /healthz
              port: {{ $verdictPort }}
            periodSeconds: 15
          livenessProbe:
            httpGet:
              path: /healthz
              port: {{ $verdictPort }}
            initialDelaySeconds: 10
            periodSeconds: 30
        {{- end }}
      volumes:
        - name: config
          configMap:
            name: {{ $configMap }}
            items:
              - key: config.yaml
                path: config.yaml
        - name: scripts
          configMap:
            name: {{ $configMap }}
            defaultMode: 0555
            items:
              - key: scan.py
                path: scan.py
              {{- if $ai }}
              - key: ai-check.py
                path: ai-check.py
              {{- end }}
        - name: request-secret
          secret:
            secretName: {{ $values.requestSecret.existingSecret | quote }}
            items:
              - key: {{ $values.requestSecret.key | quote }}
                path: request-secret
        {{- if $ai }}
        - name: ai-secret
          secret:
            secretName: {{ $values.aiCheck.existingSecret | quote }}
            items:
              - key: {{ $values.aiCheck.key | quote }}
                path: api-key
        - name: verdict-script
          configMap:
            name: {{ $configMap }}
            defaultMode: 0555
            items:
              - key: verdict-server.py
                path: verdict-server.py
        # One word per scanned file, no picture data. Without a claim the
        # words, "unsafe" and "virus" included, are gone with the pod.
        - name: verdicts
          {{- with $values.aiCheck.verdictClaim }}
          persistentVolumeClaim:
            claimName: {{ . | quote }}
          {{- else }}
          emptyDir:
            sizeLimit: 64Mi
          {{- end }}
        {{- end }}
        - name: tmp
          emptyDir: {}
{{- end -}}
