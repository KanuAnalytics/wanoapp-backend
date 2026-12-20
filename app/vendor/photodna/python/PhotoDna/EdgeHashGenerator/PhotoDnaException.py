#-----------------------------------------------------------------------------
# <copyright file="PhotoDnaException.py" company="Microsoft">
#     Copyright (c) Microsoft Corporation. All rights reserved.
# </copyright>
#-----------------------------------------------------------------------------

class PhotoDnaException(Exception):
    """Exception raised for errors in the matching library.

    Attributes:
        error -- error reported by the matching library
        message -- explanation of the error
    """

    def __init__(self, error, message = 'Matcher Error'):
        self.error = error
        self.message = message
        super().__init__(self.message)
