import re
import unicodedata
import uuid

from django.utils.text import slugify

MAX_ORIGINAL_NAME_LENGTH = 255
MAX_EXTENSION_LENGTH = 10
STORED_PATH_MAX_LENGTH = 255
STORED_REFERENCE_MAX_LENGTH = 64
STORED_LABEL_MAX_LENGTH = 16

_TURKISH = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_EXTENSION = re.compile(r"^\.[a-z0-9]{1,%d}$" % MAX_EXTENSION_LENGTH)
_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]")
_DOT_RUNS = re.compile(r"\.{2,}")


def clean_original_name(name):
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFC", _CONTROL_CHARS.sub("", name)).strip()
    if name in {"", ".", ".."}:
        return "dosya"
    if len(name) > MAX_ORIGINAL_NAME_LENGTH:
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= MAX_EXTENSION_LENGTH:
            name = stem[: MAX_ORIGINAL_NAME_LENGTH - len(ext) - 1] + "." + ext
        else:
            name = name[:MAX_ORIGINAL_NAME_LENGTH]
    return name


def safe_extension(name):
    dot = (name or "").rfind(".")
    if dot <= 0:
        return ""
    ext = name[dot:].lower()
    return ext if _SAFE_EXTENSION.match(ext) else ""


def _safe_part(text, max_length, fallback):
    text = _DOT_RUNS.sub(".", _UNSAFE_NAME_CHARS.sub("_", str(text or "")))
    return text.lstrip(".")[:max_length] or fallback


def stored_path(document_id, reference, label, original_name):
    directory = f"documents/{int(document_id)}/"
    tail = "_{}_{}{}".format(
        _safe_part(label, STORED_LABEL_MAX_LENGTH, "v"),
        uuid.uuid4().hex[:12],
        safe_extension(original_name),
    )
    room = min(STORED_REFERENCE_MAX_LENGTH, STORED_PATH_MAX_LENGTH - len(directory) - len(tail))
    return directory + _safe_part(reference, max(room, 1), "belge") + tail


def ascii_slug(text):
    return slugify((text or "").translate(_TURKISH))


def download_name(reference, flow_name, label, original_name):
    slug = ascii_slug(flow_name) or "belge"
    return f"{reference}_{slug}_{label}{safe_extension(original_name)}"
