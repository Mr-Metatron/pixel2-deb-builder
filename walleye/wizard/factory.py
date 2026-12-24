# SPDX-License-Identifier: GPL-3.0-only
"""Read the stock slot references from the owner's complete Google recovery ZIP."""
import hashlib
from importlib import import_module
from pathlib import Path
from zipfile import ZipFile

firmware = import_module("byof-firmware-extractor.walleye_firmware")


def verify_factory(path: Path, tr):
    """Check the entire recovery kit before opening its nested partition images."""
    catalog = firmware.load_catalog()
    build = catalog["build"]
    if not path.is_file():
        raise SystemExit(tr(
            f"Select Google's original Pixel 2 {build} factory ZIP with the flash-all scripts.",
            f"请选择 Google 为小屏 Pixel 2 提供的 {build} 原厂 ZIP，压缩包中应包含 flash-all 恢复脚本。"))

    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != catalog["factory_sha256"]:
            raise SystemExit(tr(
                f"The recovery ZIP does not match Google's walleye {build} download. "
                "Select the complete, unmodified factory ZIP, not the image ZIP inside it.",
                f"恢复包与 Google 发布的 walleye {build} 原厂包不匹配。请使用完整下载的原始 ZIP，"
                "不要选择里面以 image- 开头的压缩包。"))
        stream.seek(0)
        with ZipFile(stream) as outer:
            member = firmware.select_member(outer, {firmware.factory_inner_name(catalog)})
            with outer.open(member) as inner, ZipFile(inner) as images:
                # boot and dtbo include their AVB footers. vbmeta occupies only
                # the first 4 KiB of its partition. Compare each image as shipped.
                records = {}
                for name in ("boot", "dtbo", "vbmeta"):
                    image = images.getinfo(name + ".img")
                    with images.open(image) as blob:
                        records[name] = {"bytes": image.file_size,
                                         "sha256": hashlib.file_digest(blob, "sha256").hexdigest()}
                return records
