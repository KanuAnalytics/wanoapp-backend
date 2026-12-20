#-----------------------------------------------------------------------------
# <copyright file="PhotoDnaPhotoDnaOptions.py" company="Microsoft">
#     Copyright (c) Microsoft Corporation. All rights reserved.
# </copyright>
#-----------------------------------------------------------------------------

from enum import IntFlag

class PhotoDnaOptions(IntFlag):
    """
    Hash generation option flags
    """

    # No options specified. See description for default below.
    OptionNone             = 0x00000000

    # The matcher will return all results that are found for
    # the target value in all loaded sets.
    # The default query hash type is binary.
    Default                = 0x00000000

    # A mask to isolate the hash format
    HashFormatMask         = 0x000000f0

    # The hash output format is PhotoDNA Edge Hash V2.
    HashFormatEdgeV2       = 0x00000080

    # The hash output format is PhotoDNA Edge Hash V2 Base64.
    HashFormatEdgeV2Base64 = 0x00000090

    # A mask to isolate the pixel layout
    PixelLayoutMask        = 0x00001f00

    # Pixel layout is RGB, 3 bytes per pixel
    Rgb                    = 0x00000000

    # Pixel layout is BGR, 3 bytes per pixel
    Bgr                    = 0x00000000

    # Pixel layout is RGBA, 4 bytes per pixel
    Rgba                   = 0x00000100

    # Pixel layout is RGBA with pre-multiplied alpha, 4 bytes per pixel
    RgbaPm                 = 0x00000700

    # Pixel layout is BGRA, 4 bytes per pixel
    Bgra                   = 0x00000100

    # Pixel layout is ARGB, 4 bytes per pixel
    Argb                   = 0x00000200

    # Pixel layout is ABGR, 4 bytes per pixel
    Abgr                   = 0x00000200

    # Pixel layout is CMYK, 4 bytes per pixel
    Cmyk                   = 0x00000300

    # Pixel layout is GREY8, 1 byte per pixel
    Grey8                  = 0x00000400

    # Pixel layout is GREY32, 4 bytes per pixel
    Grey32                 = 0x00000500

    # Pixel layout is YCbCr, 3 bytes per pixel
    YCbCr                  = 0x00000600

    # l layout is YUV420P
    # Y = 1 byte per pixel
    # U = 1 byte per 4 pixels
    # V = 1 byte per 4 pixels
    Yuv420p                = 0x00000800

    # Check for and remove borders
    RemoveBorder           = 0x00200000

    # When using the matching or distance functions this option
    # will prevent checks for rotated and/or flipped orientations.
    NoRotateFlip           = 0x01000000

    # Data pointers passed to the function will be checked to
    # ensure valid allocated memory is referenced.
    # Note: this option will likely have a negative impact on
    # the performance of the call
    CheckMemory            = 0x20000000

    # Requests debug output to be sent to stderr.
    Verbose                = 0x40000000

    # Equivalent to Verbose + CheckMemory.
    Test                   = 0x60000000

    # No options specified. Use same options as specified for primary parameter.
    Other                  = -1

