import os
import tempfile
import uuid
import warnings
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Protocol

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.utils import secure_filename


class MediaValidationError(ValueError):
    pass


class MediaStorage(Protocol):
    def save(self, key: str, content: bytes) -> None:
        ...

    def open(self, key: str):
        ...

    def delete(self, key: str) -> None:
        ...


class LocalMediaStorage:
    def _root(self):
        configured_root = current_app.config.get("PROFILE_MEDIA_ROOT")
        root = configured_root or os.path.join(current_app.instance_path, "profile-media")
        return os.path.abspath(root)

    def _path(self, key):
        if (
            not isinstance(key, str)
            or not key
            or "\\" in key
            or key.startswith("/")
            or any(part in ("", ".", "..") for part in key.split("/"))
        ):
            raise MediaValidationError("Invalid media key.")

        root = os.path.realpath(self._root())
        path = os.path.realpath(os.path.join(root, *key.split("/")))
        if os.path.commonpath((root, path)) != root:
            raise MediaValidationError("Invalid media key.")
        return path

    def save(self, key: str, content: bytes) -> None:
        path = self._path(key)
        directory = os.path.dirname(path)
        os.makedirs(directory, mode=0o700, exist_ok=True)
        descriptor, temporary_path = tempfile.mkstemp(prefix=".upload-", dir=directory)
        try:
            with os.fdopen(descriptor, "wb") as media_file:
                media_file.write(content)
            os.replace(temporary_path, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                current_app.logger.warning("Could not restrict permissions on profile media file")
        finally:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)

    def open(self, key: str):
        return open(self._path(key), "rb")

    def delete(self, key: str) -> None:
        path = self._path(key)
        try:
            os.remove(path)
        except FileNotFoundError:
            return


def _storage():
    return current_app.extensions.get("media_storage") or LocalMediaStorage()


def _encode_uploaded_image(uploaded_file):
    if uploaded_file is None or not getattr(uploaded_file, "stream", None):
        raise MediaValidationError("Select an image to upload.")

    max_bytes = current_app.config["MAX_PROFILE_IMAGE_BYTES"]
    raw = uploaded_file.stream.read(max_bytes + 1)
    if not raw:
        raise MediaValidationError("The image file is empty.")
    if len(raw) > max_bytes:
        max_megabytes = max_bytes / (1024 * 1024)
        raise MediaValidationError(
            f"Image files must be {max_megabytes:g} MB or smaller."
        )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as image:
                if image.format not in {"JPEG", "PNG", "WEBP"}:
                    raise MediaValidationError("Upload a JPEG, PNG, or WebP image.")
                if image.width * image.height > current_app.config["MAX_PROFILE_IMAGE_PIXELS"]:
                    raise MediaValidationError("Image dimensions are too large.")
                image.verify()

            with Image.open(BytesIO(raw)) as image:
                image = ImageOps.exif_transpose(image)
                image.load()
                if "A" in image.getbands():
                    rgba = image.convert("RGBA")
                    background = Image.new("RGB", rgba.size, "white")
                    background.paste(rgba, mask=rgba.getchannel("A"))
                    image = background
                else:
                    image = image.convert("RGB")
                output = BytesIO()
                image.save(output, format="JPEG", quality=88, optimize=True)
                encoded = output.getvalue()
    except MediaValidationError:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        ValueError,
    ) as error:
        raise MediaValidationError("The uploaded file is not a valid supported image.") from error
    return encoded


def store_profile_image(profile_id, slot, uploaded_file):
    if slot not in {"profile", "cover"}:
        raise MediaValidationError("Unsupported profile image slot.")

    encoded = _encode_uploaded_image(uploaded_file)
    key = f"profile-media/{profile_id}/{slot}/{uuid.uuid4().hex}.jpg"
    _storage().save(key, encoded)
    return key, len(encoded)


def store_organization_image(organization_id, slot, uploaded_file):
    if slot not in {"logo", "cover"}:
        raise MediaValidationError("Unsupported organization image slot.")
    encoded = _encode_uploaded_image(uploaded_file)
    key = f"organization-media/{organization_id}/{slot}/{uuid.uuid4().hex}.jpg"
    _storage().save(key, encoded)
    return key, len(encoded)


def validate_organization_image(uploaded_file):
    stream = getattr(uploaded_file, "stream", None)
    if stream is None:
        raise MediaValidationError("Select an image to upload.")
    position = stream.tell()
    try:
        _encode_uploaded_image(uploaded_file)
    finally:
        stream.seek(position)


def open_profile_image(key):
    return _storage().open(key)


def delete_profile_image(key):
    if key:
        _storage().delete(key)


def store_feed_media(post_id, uploaded_file):
    if uploaded_file is None or not getattr(uploaded_file, "stream", None):
        raise MediaValidationError("Select an image or video to upload.")
    max_bytes = current_app.config["MAX_FEED_MEDIA_BYTES"]
    raw = uploaded_file.stream.read(max_bytes + 1)
    if not raw:
        raise MediaValidationError("The media file is empty.")
    if len(raw) > max_bytes:
        raise MediaValidationError("The media file exceeds the configured size limit.")

    extension = None
    media_type = None
    content_type = None
    if raw[4:8] == b"ftyp":
        media_type, content_type, extension = "video", "video/mp4", "mp4"
    elif raw.startswith(b"\x1a\x45\xdf\xa3"):
        media_type, content_type, extension = "video", "video/webm", "webm"
    else:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(raw)) as image:
                    if image.format not in {"JPEG", "PNG", "WEBP"}:
                        raise MediaValidationError("Upload a JPEG, PNG, WebP, MP4, or WebM file.")
                    if image.width * image.height > current_app.config["MAX_PROFILE_IMAGE_PIXELS"]:
                        raise MediaValidationError("Image dimensions are too large.")
                    image.verify()
                with Image.open(BytesIO(raw)) as image:
                    image = ImageOps.exif_transpose(image)
                    image.load()
                    if "A" in image.getbands():
                        rgba = image.convert("RGBA")
                        background = Image.new("RGB", rgba.size, "white")
                        background.paste(rgba, mask=rgba.getchannel("A"))
                        image = background
                    else:
                        image = image.convert("RGB")
                    output = BytesIO()
                    image.save(output, format="JPEG", quality=88, optimize=True)
                    raw = output.getvalue()
            media_type, content_type, extension = "image", "image/jpeg", "jpg"
        except MediaValidationError:
            raise
        except (
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
            UnidentifiedImageError,
            OSError,
            ValueError,
        ) as error:
            raise MediaValidationError(
                "The uploaded file is not a supported image or video."
            ) from error

    key = f"feed-media/{post_id}/{uuid.uuid4().hex}.{extension}"
    _storage().save(key, raw)
    return key, media_type, content_type, len(raw)


def open_media(key):
    return _storage().open(key)


def delete_media(key):
    if key:
        _storage().delete(key)


def store_private_document(application_id, uploaded_file):
    if uploaded_file is None or not getattr(uploaded_file, "stream", None):
        raise MediaValidationError("Select a document to upload.")
    max_bytes = current_app.config["MAX_RECRUITMENT_DOCUMENT_BYTES"]
    raw = uploaded_file.stream.read(max_bytes + 1)
    if not raw:
        raise MediaValidationError("The document file is empty.")
    if len(raw) > max_bytes:
        raise MediaValidationError("The document exceeds the configured size limit.")

    original_name = secure_filename(getattr(uploaded_file, "filename", "") or "")
    if not original_name:
        raise MediaValidationError("The document filename is invalid.")
    extension = os.path.splitext(original_name)[1].lower()
    if raw.startswith(b"%PDF-") and extension == ".pdf":
        content_type = "application/pdf"
    elif extension == ".docx":
        try:
            with zipfile.ZipFile(BytesIO(raw)) as archive:
                names = archive.namelist()
                uncompressed_size = sum(item.file_size for item in archive.infolist())
                if (
                    len(names) > 1000
                    or uncompressed_size > max_bytes * 20
                    or any(
                        part == ".."
                        for name in names
                        for part in name.replace("\\", "/").split("/")
                    )
                    or any(name.startswith("/") for name in names)
                    or "[Content_Types].xml" not in names
                    or "word/document.xml" not in names
                    or any(name.lower().endswith("vbaproject.bin") for name in names)
                ):
                    raise MediaValidationError("Upload a valid, macro-free DOCX document.")
                if any(item.flag_bits & 0x1 for item in archive.infolist()):
                    raise MediaValidationError("Encrypted documents are not supported.")
        except zipfile.BadZipFile as error:
            raise MediaValidationError("Upload a valid PDF or DOCX document.") from error
        content_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        raise MediaValidationError("Upload a PDF or DOCX document with a matching file extension.")

    key = f"application-documents/{application_id}/{uuid.uuid4().hex}{extension}"
    _storage().save(key, raw)
    return key, original_name[:255], content_type, len(raw)