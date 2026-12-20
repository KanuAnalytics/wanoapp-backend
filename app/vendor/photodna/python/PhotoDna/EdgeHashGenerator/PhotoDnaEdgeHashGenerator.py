#-----------------------------------------------------------------------------
# <copyright file="PhotoDnaEdgeHashGenerator.py" company="Microsoft">
#     Copyright (c) Microsoft Corporation. All rights reserved.
# </copyright>
#-----------------------------------------------------------------------------

#  Library name is something like:
#     <libName><-os><-cpu>.so<version>
#     <libName><-cpu><version>.dll
#

import os, sys, errno
from typing import Any
import ctypes

try:
    from numpy import ndarray as numpy_ndarray
except:
    pass

# Function to return a library path should it be in the same folder
# or desendant folder as the current file
def _GetResourceFileName(libname):
    _dir = os.path.realpath(__file__)
    _default = os.path.join(_dir, libname)
    while _dir != os.path.dirname(_dir):
        _dir = os.path.dirname(_dir)
        _res = os.path.join(_dir, libname)
        if os.path.exists(_res):
            return _res
    return _default

from PhotoDna.EdgeHashGenerator.__init__ import *

class PhotoDnaEdgeHashGenerator(object):
    _libraryPrefix = "lib"
    _libraryBaseName = "EdgeHashGenerator"
    _libraryVersionNumber = "1.05"
    _libraryHandle = None
    _libraryInstance = None
    _closeHandleOnExit = False
    _TypeCArgObject = type(ctypes.byref(ctypes.c_int(-1)))

    @staticmethod
    def CastToStr(item):
        if (isinstance(item, str)):
            return ctypes.create_string_buffer(item.encode('ascii'))
        if (isinstance(item, bytes)):
            return ctypes.create_string_buffer(item.decode(encoding='UTF-8'))
        return ctypes.create_string_buffer(str(item).encode('ascii'))

    @staticmethod
    def CastToCharPtr(item):
        return PhotoDnaEdgeHashGenerator.CastToStr(item)

    @staticmethod
    def CastToFlag(item):
        try:
            return int(item)
        except:
            return item.value

    @staticmethod
    def CastToEnum(item):
        try:
            return int(item)
        except:
            return item.value

    @staticmethod
    def CastToInt(item):
        try:
            return int(item)
        except:
            try:
                return item.value
            except:
                return int(item) # repeat to generate a meaningful error

    @staticmethod
    def CastToDouble(item):
        try:
            return float(item)
        except:
            try:
                return float(item.value)
            except:
                return float(item) # repeat to generate a meaningful error

    @staticmethod
    def CastToPtr(item):
        if item is None: return None
        if isinstance(item, bytes): return item
        if isinstance(item, bytearray): return (ctypes.c_char*len(item)).from_buffer(item)
        if isinstance(item, str): return item.encode()
        if isinstance(item, ctypes.Array): return item
        if hasattr(item,'_libraryArray_'): return ctypes.pointer(item)
        if isinstance(item, ctypes.c_void_p): return item
        if isinstance(item, PhotoDnaEdgeHashGenerator._TypeCArgObject): return item
        try:
            if hasattr(item[0],'_libraryArray_'): return ctypes.pointer(item)
            if hasattr(item[0][0],'_libraryArray_'): return ctypes.pointer(item)
        except:
            pass
        try:
            if isinstance(item, numpy_ndarray): return ctypes.c_void_p(item.ctypes.data)
        except:
            pass
        try:
            return ctypes.c_void_p(item)
        except:
            return ctypes.pointer(item)

    @staticmethod
    def CastToIntPtr(item):
        return PhotoDnaEdgeHashGenerator.CastToPtr(item)

    @staticmethod
    def CastToBytePtr(item):
        return PhotoDnaEdgeHashGenerator.CastToPtr(item)

    @staticmethod
    def _CheckModule(item):
        if item in sys.modules:
            return True
        for m in sys.modules:
            if item == m.split(" ", 1)[0]:
                return True
        return False

    def _FindLibrary(self, directory = "./", verbose = False):
        if self._libraryHandle != None: return
        try:
            self._libraryPath = os.path.dirname(os.path.abspath(__file__)) + os.sep
        except:
            self._libraryPath = os.getcwd() + os.sep

        self._libraryName = self._libraryPrefix + self._libraryBaseName

        archDir = ""
        try:
            processor = os.uname()[4].lower()
        except:
            import platform
            processor = platform.machine().lower()

        try:
            if processor.startswith("armv"):
                if int(processor[4:]) >= 8:
                    processor = "arm64"
                else:
                    processor = "arm32"
        except:
            pass

        if processor in ["aarch64", "aarch", "armv8l", "arm64"]:
            if sys.maxsize > (1<<32):
                self._libraryName += "-arm64"
                archDir = "ARM64/"
            else:
                self._libraryName += "-arm32"
                archDir = "ARM32/"
        elif processor in ["x86", "i386", "i686"]:
            self._libraryName += "-x86"
            archDir = "x86/"
        elif processor.startswith("arm"):  # arm armv7l arm32
            self._libraryName += "-arm32"
            archDir = "ARM32/"
        else:
            if sys.maxsize > (1<<32):
                archDir = "x64/"
            else:
                self._libraryName += "-x86"
                archDir = "x86/"

        if sys.platform[0:6].lower() == "darwin":
            self._libraryName += "-macos"

        # determine location of library from OS and script directory
        if sys.platform[0:3].lower() == "win":
            self._libraryName += "." + self._libraryVersionNumber + ".dll"
        else:
            self._libraryName += ".so." + self._libraryVersionNumber

        # Load the library into memory. Try source path, then default
        paths = []

        paths.append(directory + "/../lib/" + self._libraryName)
        paths.append(directory + "/../clientlibrary/" + self._libraryName)
        paths.append(directory + "/../../lib/" + self._libraryName)
        paths.append(directory + "/../../clientlibrary/" + self._libraryName)
        paths.append("./lib/" + self._libraryName)
        paths.append("./clientlibrary/" + self._libraryName)
        paths.append("../lib/" + self._libraryName)
        paths.append("../clientlibrary/" + self._libraryName)
        paths.append("../../lib/" + self._libraryName)
        paths.append("../../clientlibrary/" + self._libraryName)
        paths.append(directory + "/" + self._libraryName)
        paths.append(_GetResourceFileName(self._libraryName))
        paths.append(self._libraryPath + self._libraryName)
        paths.append(self._libraryName)

        verbose_ = os.environ.get("PHOTODNA_EDGEHASHGENERATOR_VERBOSE", None)
        if verbose_ is not None:
            if len(verbose_) > 0:
                if verbose_[0] == "y" or verbose_[0] == "Y":
                   verbose = True

        path_ = os.environ.get("PHOTODNA_EDGEHASHGENERATOR", None)
        if path_ is not None:
            if path_ == "": path_ = "."
            paths.append(path_ + "/" + self._libraryName)
            paths.append(path_ + "/library/" + self._libraryName)
            paths.append(path_ + "/clientlibrary/" + self._libraryName)

        for path in paths:
            try: # Path + name
                if verbose: print("Checking for library:", path)
                if not os.path.exists(path): continue
                self._libraryHandle = ctypes.cdll.LoadLibrary(path)
                self._libraryPath = path
                break
            except Exception as e:
                self._libraryHandle = None
                if str(e).endswith("is not defined"):
                    if verbose: print("Error:",e, file = sys.stderr)
                    break
        if self._libraryHandle == None:
            self._libraryPath = None
            if verbose: print("Library not found", file = sys.stderr)
        elif verbose:
            print("Library found:", self._libraryPath)

    def __init__(self, libraryPath = "", maxThreads = 1, verbose = False):
        self._FindLibrary(libraryPath, verbose)
        if self._libraryHandle is None:
            if os.name == 'nt':
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), self._libraryName +
                    " - You may need to install the Visual C++ redistributable package. (See https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)")
            else:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), self._libraryName)

        self._fEdgeHashGeneratorInit = self._libraryHandle.EdgeHashGeneratorInit
        self._fEdgeHashGeneratorInit.restype = ctypes.c_void_p
        self._fEdgeHashGeneratorInit.argtypes = [ctypes.c_char_p, ctypes.c_int]


        self._fEdgeHashGeneratorRelease = self._libraryHandle.EdgeHashGeneratorRelease
        self._fEdgeHashGeneratorRelease.restype = None
        self._fEdgeHashGeneratorRelease.argtypes = [ctypes.c_void_p]

        self._fGetErrorNumber = self._libraryHandle.GetErrorNumber
        self._fGetErrorNumber.restype = ctypes.c_int
        self._fGetErrorNumber.argtypes = [ctypes.c_void_p]

        self._fGetErrorString = self._libraryHandle.GetErrorString
        self._fGetErrorString.restype = ctypes.c_char_p
        self._fGetErrorString.argtypes = [ctypes.c_void_p, ctypes.c_int]

        self._fLibraryVersion = self._libraryHandle.LibraryVersion
        self._fLibraryVersion.restype = ctypes.c_int
        self._fLibraryVersion.argtypes = [ctypes.c_void_p]

        self._fLibraryVersionMajor = self._libraryHandle.LibraryVersionMajor
        self._fLibraryVersionMajor.restype = ctypes.c_int
        self._fLibraryVersionMajor.argtypes = [ctypes.c_void_p]

        self._fLibraryVersionMinor = self._libraryHandle.LibraryVersionMinor
        self._fLibraryVersionMinor.restype = ctypes.c_int
        self._fLibraryVersionMinor.argtypes = [ctypes.c_void_p]

        self._fLibraryVersionPatch = self._libraryHandle.LibraryVersionPatch
        self._fLibraryVersionPatch.restype = ctypes.c_int
        self._fLibraryVersionPatch.argtypes = [ctypes.c_void_p]

        self._fLibraryVersionText = self._libraryHandle.LibraryVersionText
        self._fLibraryVersionText.restype = ctypes.c_char_p
        self._fLibraryVersionText.argtypes = [ctypes.c_void_p]

        self._fPhotoDnaEdgeHash = self._libraryHandle.PhotoDnaEdgeHash
        self._fPhotoDnaEdgeHash.restype = ctypes.c_int
        self._fPhotoDnaEdgeHash.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]

        self._fPhotoDnaEdgeHashBorder = self._libraryHandle.PhotoDnaEdgeHashBorder
        self._fPhotoDnaEdgeHashBorder.restype = ctypes.c_int
        self._fPhotoDnaEdgeHashBorder.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]

        self._fPhotoDnaEdgeHashBorderSub = self._libraryHandle.PhotoDnaEdgeHashBorderSub
        self._fPhotoDnaEdgeHashBorderSub.restype = ctypes.c_int
        self._fPhotoDnaEdgeHashBorderSub.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]

        self._fPhotoDnaEdgeHashSub = self._libraryHandle.PhotoDnaEdgeHashSub
        self._fPhotoDnaEdgeHashSub.restype = ctypes.c_int
        self._fPhotoDnaEdgeHashSub.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]


        self._libraryInstance = self._fEdgeHashGeneratorInit(self.CastToCharPtr(libraryPath), maxThreads)

    def CloseHandleOnExit(closeHandleOnExit = True):
        self._closeHandleOnExit = closeHandleOnExit

    def __del__(self):
        """
        Close down the library connection
        """
        if self._libraryInstance:
            self._fEdgeHashGeneratorRelease(self._libraryInstance)
            self._libraryInstance = None

        if self._libraryHandle and self._closeHandleOnExit:
            try:
                handle = self._libraryHandle._handle
                del (self._libraryHandle)
                self._libraryHandle = None
                if os.name == 'nt':
                    import ctypes.wintypes
                    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
                    kernel32.FreeLibrary.argtypes = [ctypes.wintypes.HMODULE]
                    kernel32.FreeLibrary(handle)
                else:
                    ctypes.cdll.LoadLibrary('libdl.so').dlclose(handle)
            except:
                pass

    def GetErrorNumber(self) -> int:
        """
        <summary>
            Retrieve the Error number (or 0) from the instance creation
        </summary>
        <returns>Error number</returns>
        """
        result = self._fGetErrorNumber(self._libraryInstance)
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def LibraryVersion(self) -> int:
        """
        <summary>
            Returns the version number for the library
        </summary>
        <returns>Version: high 16 bits = major low 16 bits = minor</returns>
        """
        result = self._fLibraryVersion(self._libraryInstance)
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def LibraryVersionMajor(self) -> int:
        """
        <summary>
            Returns the Major version number for the library
        </summary>
        <returns>Version number major value</returns>
        """
        result = self._fLibraryVersionMajor(self._libraryInstance)
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def LibraryVersionMinor(self) -> int:
        """
        <summary>
            Returns the Minor version number for the library
        </summary>
        <returns>Version number major value</returns>
        """
        result = self._fLibraryVersionMinor(self._libraryInstance)
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def LibraryVersionPatch(self) -> int:
        """
        <summary>
            Returns the Patch version number for the library
        </summary>
        <returns>Version number patch value</returns>
        """
        result = self._fLibraryVersionPatch(self._libraryInstance)
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def PhotoDnaEdgeHash(self, imageData:Any, hashValue:Any, width:int, height:int, stride:int = 0, options:PhotoDnaOptions = PhotoDnaOptions.Default) -> int:
        """
        <summary>
            Computes the RobustHash of a image.
            While this function supports the option RemoveBorder, it does not return details of the border.
            Please refer to Function PhotoDnaEdgeHashBorder which provides additional details.
        </summary>
        <param name="imageData">
            Pointer to the image pixels. The buffer layout should correspond to the pixel layout specified in options.
        </param>
        <param name="hashValue">A return byte array for the computed hash</param>
        <param name="width">Width of the image in pixels</param>
        <param name="height">Height of the image in pixels</param>
        <param name="stride">Stride (row length) of the image in bytes,
               or 0 if this should be calculated from the image dimensions
        </param>
        <param name="options">Options including border removal and the pixel format of the image</param>
        <returns>Error number (or 0)</returns>
        """
        result = self._fPhotoDnaEdgeHash(self._libraryInstance, self.CastToBytePtr(imageData), self.CastToBytePtr(hashValue), width, height, stride, self.CastToEnum(options))
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def PhotoDnaEdgeHashBorder(self, imageData:Any, hashResults:Any, maxHashCount:int, width:int, height:int, stride:int = 0, options:PhotoDnaOptions = PhotoDnaOptions.Default) -> int:
        """
        <summary>
            Computes the RobustHash of a image with border removal.
            Hashes for the original image and a hash for the image with borders removed
            are returned.
        </summary>
        <param name="imageData">
            Pointer to the image pixels. The buffer layout should correspond to the pixel layout specified in options.
        </param>
        <param name="hashResults">A return HashResult array (of at least 2 entries) for the computed hashes</param>
        <param name="maxHashCount">Size of the HashResult array</param>
        <param name="width">Width of the image in pixels</param>
        <param name="height">Height of the image in pixels</param>
        <param name="stride">Stride (row length) of the image in bytes,
               or 0 if this should be calculated from the image dimensions
        </param>
        <param name="options">Options including the pixel format of the image</param>
        <returns>Number of hashes returned or error number</returns>
        """
        result = self._fPhotoDnaEdgeHashBorder(self._libraryInstance, self.CastToBytePtr(imageData), self.CastToIntPtr(hashResults), maxHashCount, width, height, stride, self.CastToEnum(options))
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def PhotoDnaEdgeHashBorderSub(self, imageData:Any, hashResults:Any, maxHashCount:int, width:int, height:int, stride:int = 0, x:int = -1, y:int = -1, w:int = -1, h:int = -1, options:PhotoDnaOptions = PhotoDnaOptions.Default) -> int:
        """
        <summary>
            Computes the RobustHash for the specified sub-section of an image with border removal.
            Hashes for the sub image and a hash for the sub image with borders removed
            are returned.
        </summary>
        <param name="imageData">
            Pointer to the image pixels. The buffer layout should correspond to the pixel layout specified in options.
        </param>
        <param name="hashResults">A return HashResult array for the computed hashes</param>
        <param name="maxHashCount">Size of the HashResult array</param>
        <param name="width">Width of the image in pixels</param>
        <param name="height">Height of the image in pixels</param>
        <param name="stride">Stride (row length) of the image in bytes,
               or 0 if this should be calculated from the image dimensions
        </param>
        <param name="x">left position within the provided image</param>
        <param name="y">top position within the provided image</param>
        <param name="h">height within the provided image</param>
        <param name="w">width within the provided image</param>
        <param name="options">Options including the pixel format of the image</param>
        <returns>Number of hashes returned or error number</returns>
        """
        result = self._fPhotoDnaEdgeHashBorderSub(self._libraryInstance, self.CastToBytePtr(imageData), self.CastToIntPtr(hashResults), maxHashCount, width, height, stride, x, y, w, h, self.CastToEnum(options))
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def PhotoDnaEdgeHashSub(self, imageData:Any, hashValue:Any, width:int, height:int, stride:int = 0, x:int = -1, y:int = -1, w:int = -1, h:int = -1, options:PhotoDnaOptions = PhotoDnaOptions.Default) -> int:
        """
        <summary>
            Computes the RobustHash for the specified sub-section of an image.
            While this function supports the option RemoveBorder, it does not return details of the border.
            Please refer to Function PhotoDnaEdgeHashBorderSub which provides additional details.
        </summary>
        <param name="imageData">
            Pointer to the image pixels. The buffer layout should correspond to the pixel layout specified in options.
        </param>
        <param name="hashValue">A return byte array for the computed hash</param>
        <param name="width">Width of the image in pixels</param>
        <param name="height">Height of the image in pixels</param>
        <param name="stride">Stride (row length) of the image in bytes,
               or 0 if this should be calculated from the image dimensions
        </param>
        <param name="x">left position within the provided image</param>
        <param name="y">top position within the provided image</param>
        <param name="h">height within the provided image</param>
        <param name="w">width within the provided image</param>
        <param name="options">Options including border removal and the pixel format of the image</param>
        <returns>Error number (or 0)</returns>
        """
        result = self._fPhotoDnaEdgeHashSub(self._libraryInstance, self.CastToBytePtr(imageData), self.CastToBytePtr(hashValue), width, height, stride, x, y, w, h, self.CastToEnum(options))
        if result < 0:
            raise PhotoDnaException(result,
                f': {self.GetErrorString(result)}')
        return result

    def GetErrorString(self, error):
        """
        <summary>
            Return the Error description for a given Error
        </summary>
        <param name="error">Error number</param>
        <returns>Error description for the provided Error number</returns>
        """
        return self._fGetErrorString(self._libraryInstance, error).decode('ascii')

    def LibraryVersionText(self):
        """
        <summary>
            Returns the version number for the library in Text Format
        </summary>
        <returns>Version</returns>
        """
        return self._fLibraryVersionText(self._libraryInstance).decode('ascii')

    @property
    def _LibraryVersion(self):
        """
        <summary>
            Returns the version number for the library
        </summary>
        <returns>Version: high 16 bits = major low 16 bits = minor</returns>
        """
        if hasattr(self, "_LibraryVersionCached"): return self._LibraryVersionCached
        self._LibraryVersionCached = self.LibraryVersion()
        return self._LibraryVersionCached

    @property
    def _LibraryVersionMajor(self):
        """
        <summary>
            Returns the Major version number for the library
        </summary>
        <returns>Version number major value</returns>
        """
        if hasattr(self, "_LibraryVersionMajorCached"): return self._LibraryVersionMajorCached
        self._LibraryVersionMajorCached = self.LibraryVersionMajor()
        return self._LibraryVersionMajorCached

    @property
    def _LibraryVersionMinor(self):
        """
        <summary>
            Returns the Minor version number for the library
        </summary>
        <returns>Version number major value</returns>
        """
        if hasattr(self, "_LibraryVersionMinorCached"): return self._LibraryVersionMinorCached
        self._LibraryVersionMinorCached = self.LibraryVersionMinor()
        return self._LibraryVersionMinorCached

    @property
    def _LibraryVersionPatch(self):
        """
        <summary>
            Returns the Patch version number for the library
        </summary>
        <returns>Version number patch value</returns>
        """
        if hasattr(self, "_LibraryVersionPatchCached"): return self._LibraryVersionPatchCached
        self._LibraryVersionPatchCached = self.LibraryVersionPatch()
        return self._LibraryVersionPatchCached

