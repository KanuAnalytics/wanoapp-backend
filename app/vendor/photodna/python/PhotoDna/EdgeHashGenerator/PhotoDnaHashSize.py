#-----------------------------------------------------------------------------
# <copyright file="PhotoDnaHashSize.py" company="Microsoft">
#     Copyright (c) Microsoft Corporation. All rights reserved.
# </copyright>
#-----------------------------------------------------------------------------

from enum import IntFlag

class HashSize(IntFlag):
    """
    Sizes of the supported hash types
    """

    # Edge V2 format
    EdgeV2                 = 0x0000039c

    # Edge V2 format base64
    EdgeV2Base64           = 0x000004d0

    # Maximum hash size
    MaxSize                = 0x000004d0

