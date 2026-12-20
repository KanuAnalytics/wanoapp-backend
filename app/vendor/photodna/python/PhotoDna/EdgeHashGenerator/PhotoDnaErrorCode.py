#-----------------------------------------------------------------------------
# <copyright file="PhotoDnaErrorCode.py" company="Microsoft">
#     Copyright (c) Microsoft Corporation. All rights reserved.
# </copyright>
#-----------------------------------------------------------------------------

from enum import IntFlag

class ErrorCode(IntFlag):
    """
    All errors returned are negative integers. The library may return one of the
    errors listed below.
    """

    # An undetermined error occurred.
    ErrorUnknown           = -7000

    # Failed to allocate memory.
    ErrorMemoryAllocationFailed = -7001

    # General failure within the library.
    ErrorLibraryFailure    = -7002

    # System memory exception occured.
    ErrorMemoryAccess      = -7003

    # Hash that does not conform to PhotoDNA specifications.
    ErrorInvalidHash       = -7004

    # An invalid character was contained in a Base64 or Hex hash.
    ErrorHashFormatInvalidCharacters = -7005

    # Provided image had a dimension less than 50 pixels
    ErrorImageTooSmall     = -7006

    # An border was not detected for the image
    ErrorNoBorder          = -7007

    # An invalid argument was passed to the function
    ErrorBadArgument       = -7008

    # The image has few or no gradients
    ErrorImageIsFlat       = -7009

    # Provided image had a dimension less than 50 pixels
    ErrorNoBorderImageTooSmall = -7010

    # Not a known source image format
    ErrorSourceFormatUnknown = -7011

    # Stride shoudl be 0, or greater than or equal to width in bytes
    ErrorInvalidStride     = -7012

    # The sub region area is not within the boundaries of the image
    ErrorInvalidSubImage   = -7013

