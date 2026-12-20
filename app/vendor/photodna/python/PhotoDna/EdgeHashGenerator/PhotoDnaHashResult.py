#-----------------------------------------------------------------------------
# <copyright file="PhotoDnaHashResult.py" company="Microsoft">
#     Copyright (c) Microsoft Corporation. All rights reserved.
# </copyright>
#-----------------------------------------------------------------------------

import ctypes

class HashResult(ctypes.Structure):
    # <summary>
    # Return table entry used for calls with border detection.
    # If a border is found, the hash with the border removed
    # will be in the second instance.
    # result will be:
    #     <0 if an error occured
    #     1 if no border was found
    #     2 if a border was found
    # The hash will be in the format requested which will be noted in the format field.
    # </summary>

    _pack_ = 1
    _fields_ = [
        # error code if less than 0
        ('result', ctypes.c_int),

        # hash format
        ('hashFormat', ctypes.c_int),

        # left position within the provided image
        ('headerDimensionsImageX', ctypes.c_int),

        # top position within the provided image
        ('headerDimensionsImageY', ctypes.c_int),

        # width within the provided image
        ('headerDimensionsImageW', ctypes.c_int),

        # height within the provided image
        ('headerDimensionsImageH', ctypes.c_int),

        # the hash in the format requested
        ('hash', ctypes.c_uint8 * 1232),

        ('reserved0', ctypes.c_int),

        ('reserved1', ctypes.c_int),

        ('reserved2', ctypes.c_int),

        ('reserved3', ctypes.c_int),

        ('reserved4', ctypes.c_int),

        ('reserved5', ctypes.c_int)
    ]
    hashMatcher = True

    def copy(self):
        cpy = type(self)()
        ctypes.pointer(cpy)[0] = self
        return cpy

    def dict(self):
        value = {}
        value["result"] = self.result
        value["hashFormat"] = self.hashFormat
        value["headerDimensionsImageX"] = self.headerDimensionsImageX
        value["headerDimensionsImageY"] = self.headerDimensionsImageY
        value["headerDimensionsImageW"] = self.headerDimensionsImageW
        value["headerDimensionsImageH"] = self.headerDimensionsImageH
        value["hash"] = self.Hash()
        value["reserved0"] = self.reserved0
        value["reserved1"] = self.reserved1
        value["reserved2"] = self.reserved2
        value["reserved3"] = self.reserved3
        value["reserved4"] = self.reserved4
        value["reserved5"] = self.reserved5
        return value

    def __getitem__(self,key):

        return getattr(self,key)

    def __iter__(self):
        dict_ = self.dict()
        for key in dict_:
            yield(key, dict_[key])

    def __repr__(self):
        rep = []
        rep.append(f"result: {self.result}")
        rep.append(f"hashFormat: {self.hashFormat}")
        rep.append(f"headerDimensionsImageX: {self.headerDimensionsImageX}")
        rep.append(f"headerDimensionsImageY: {self.headerDimensionsImageY}")
        rep.append(f"headerDimensionsImageW: {self.headerDimensionsImageW}")
        rep.append(f"headerDimensionsImageH: {self.headerDimensionsImageH}")
        rep.append(self.Hash())
        rep.append(f"reserved0: {self.reserved0}")
        rep.append(f"reserved1: {self.reserved1}")
        rep.append(f"reserved2: {self.reserved2}")
        rep.append(f"reserved3: {self.reserved3}")
        rep.append(f"reserved4: {self.reserved4}")
        rep.append(f"reserved5: {self.reserved5}")
        return ', '.join(rep)


    def Hash(self):
        if (self.hashFormat & (7<<4)) == 0: # if binary format
            return ','.join([str(self.hash[i]) for i in range(144)])
        return ''.join([chr(i) for i in self.hash]).rstrip('\x00')
