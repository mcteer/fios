"""Validate the restricted RGB PNG representation used for campaign media."""

import struct
import zlib

_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def valid_png(png, size, limit):
    if not isinstance(png, bytes) or not 45 <= len(png) <= limit or not png.startswith(_SIGNATURE):
        return False
    if (not isinstance(size, (list, tuple)) or len(size) != 2
            or not all(type(value) is int and 1 <= value <= 1600 for value in size)):
        return False
    width, height = size
    stride = width * 3 + 1
    expected = stride * height
    decoder = zlib.decompressobj()
    raster = bytearray()
    offset = len(_SIGNATURE)
    image_data = False
    try:
        while offset + 12 <= len(png):
            length, kind = struct.unpack_from(">I4s", png, offset)
            start, end = offset + 8, offset + 8 + length
            if end + 4 > len(png):
                return False
            payload = png[start:end]
            if zlib.crc32(payload, zlib.crc32(kind)) != struct.unpack_from(">I", png, end)[0]:
                return False
            if offset == len(_SIGNATURE):
                if kind != b"IHDR" or payload != struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0):
                    return False
            elif kind == b"IDAT":
                image_data = True
                raster.extend(decoder.decompress(payload, expected + 1 - len(raster)))
                if len(raster) > expected or decoder.unconsumed_tail or decoder.unused_data:
                    return False
            elif kind == b"IEND":
                return (not length and end + 4 == len(png) and image_data and decoder.eof
                        and len(raster) == expected and all(value < 5 for value in raster[::stride]))
            else:
                return False
            offset = end + 4
    except zlib.error:
        return False
    return False
