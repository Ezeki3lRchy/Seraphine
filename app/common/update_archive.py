"""Bound the work done between stop checks when unpacking a Windows update.

py7zr 1.1.4's public blocksize does not cap decoder output. Keep the version-
specific adapter here. The stock worker still handles paths, metadata, CRCs,
the output size check and decoding of the archive header. No global patches.
"""
import lzma

from py7zr import SevenZipFile
from py7zr.compressor import SevenZipDecompressor
from py7zr.py7zr import Worker


# Large, highly compressible members can otherwise allocate several copies of
# up to 128 MB. Limit input too, so the decoder doesn't buffer a whole solid
# stream while returning small files. These bounds do not include its dictionary.
INPUT_BYTES = 16 * 1024
OUTPUT_BYTES = 1024 * 1024


class _Decoder(SevenZipDecompressor):
    def __init__(self, folder, packedSize, stop):
        super().__init__(folder.coders, packedSize, folder.unpacksizes, folder.crc,
                         folder.password, blocksize=INPUT_BYTES)
        self.stop = stop
        self.lzma = self.chain[0] if len(self.chain) == 1 and isinstance(self.chain[0], lzma.LZMADecompressor) else None

    def _read_data(self, fp):
        # A solid stream may begin with thousands of small files. Feeding
        # another block per file would queue the compressed tail inside LZMA.
        if self.lzma is not None and not self.lzma.needs_input:
            return b''
        return super()._read_data(fp)

    def decompress(self, fp, max_length=-1):
        if self.stop is not None and self.stop.is_set():
            raise InterruptedError("update paused")
        limit = OUTPUT_BYTES if max_length < 0 else min(max_length, OUTPUT_BYTES)
        draining = self.lzma is not None and not self.lzma.needs_input
        data = super().decompress(fp, limit)
        if draining and not data and self.lzma.needs_input:
            # A buffered block can end exactly at a member boundary. Feed the
            # next block now so the worker sees forward progress on this call.
            return super().decompress(fp, limit)
        return data


class _UpdateWorker(Worker):
    def __init__(self, archive, stop):
        super().__init__(archive.files, archive.afterheader, archive.header)
        self.stop = stop
        self.folder = None

    def decompress(self, fp, folder, fq, size, compressed_size, src_end, q=None):
        # Each 7z folder has its own compressed stream. Reuse its decoder
        # across members and release it before allocating the next dictionary.
        if self.folder is not folder:
            if self.folder is not None:
                self.folder.decompressor = None
            self.folder = folder
            folder.decompressor = _Decoder(folder, compressed_size, self.stop)
        return super().decompress(fp, folder, fq, size, compressed_size, src_end, q)


def extractPackage(archive, dest, stop=None):
    # Passing an open stream keeps all folders on this one worker. With a path,
    # py7zr can start a thread (and a separate decoder) per folder.
    if stop is not None and stop.is_set():
        raise InterruptedError("update paused")
    with open(archive, 'rb') as stream, SevenZipFile(stream, 'r') as package:
        package.worker = _UpdateWorker(package, stop)
        package.extractall(dest)
