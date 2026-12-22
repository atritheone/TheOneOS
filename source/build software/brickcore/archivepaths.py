"""Shared ZIP/tar name checks for Brick and Array. No extraction or GUI imports."""

import re
import stat
import unicodedata


class Members:
    def __init__(self, max_files, max_size, max_total, max_ratio):
        self.max_files, self.max_size = max_files, max_size
        self.max_total, self.max_ratio = max_total, max_ratio
        self.entries, self.directories = {}, {}
        self.total = 0

    def add(self, name, tier, size, compressed=None):
        if not isinstance(name, str) or len(name.encode()) > 4096 or "\\" in name or "\0" in name:
            raise ValueError("invalid archive member")
        if tier:
            name = name.removesuffix("/")
        bits = name.split("/")
        if (
            len(bits) > 128
            or re.match(r"^[a-zA-Z]:", name)
            or any(
                s in ("", ".", "..") or len(s.encode()) > 255 or any(ord(ch) < 32 for ch in s) for s in bits
            )
        ):
            raise ValueError("unsafe archive path")
        if (
            len(self.entries) >= self.max_files
            or not 0 <= size <= self.max_size
            or self.total + size > self.max_total
            or tier
            and size
            or compressed is not None
            and size > max(65536, compressed * self.max_ratio)
        ):
            raise ValueError("archive expansion limit")
        for index in range(len(bits)):
            spelling = "/".join(bits[: index + 1])
            key = unicodedata.normalize("NFC", spelling).casefold()
            folder = index < len(bits) - 1 or tier
            if key in self.entries and (index == len(bits) - 1 or not self.entries[key]):
                raise ValueError("archive name collision")
            if key in self.directories and (not folder or self.directories[key] != spelling):
                raise ValueError("archive name collision")
            if folder:
                self.directories[key] = spelling
        self.entries[key] = tier
        self.total += size
        return name

    def zip(self, info):
        mode = stat.S_IFMT(info.external_attr >> 16)
        if (
            info.flag_bits & 1
            or mode not in (0, stat.S_IFDIR, stat.S_IFREG)
            or info.orig_filename != info.filename
        ):
            raise ValueError("unsupported archive member")
        return self.add(info.filename, info.is_dir(), info.file_size, info.compress_size)
