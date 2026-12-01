from __future__ import annotations

from enum import Enum


class RGBColorSpaces(Enum):
    sRGB = "sRGB"
    DCI_P3 = "DCI-P3"
    DisplayP3 = "Display P3"
    AdobeRGB = "Adobe RGB (1998)"
    ITU_R_BT2020 = "ITU-R BT.2020"
    ProPhotoRGB = "ProPhoto RGB"
    ACES2065_1 = "ACES2065-1"


class RGBtoRAWMethod(Enum):
    hanatos2025 = "hanatos2025"
    mallett2019 = "mallett2019"


class RawWhiteBalance(Enum):
    as_shot = "as_shot"
    daylight = "daylight"
    tungsten = "tungsten"
    custom = "custom"


class AutoExposureMethods(Enum):
    center_weighted = "center_weighted"
    matrix = "matrix"
    multi_zone = "multi_zone"
    partial = "partial"
    highlight_weighted = "highlight_weighted"
    median = "median"
    average = "average"


class NapariInterpolationModes(Enum):
    nearest = "nearest"
    linear = "linear"
    cubic = "cubic"
    spline16 = "spline16"
    spline36 = "spline36"
    lanczos = "lanczos"
    blackman = "blackman"


class DiffusionFilterFamilies(Enum):
    glimmerglass = "glimmerglass"
    black_pro_mist = "black_pro_mist"
    pro_mist = "pro_mist"
    cinebloom = "cinebloom"


class InputGamutCompressAlgorithms(Enum):
    xy = "xy"
    oklch = "oklch"


class OutputGamutCompressAlgorithms(Enum):
    off = "off"
    oklch = "oklch"
    aces_rgc = "aces_rgc"
    oklrab = "oklrab"
    jzazbz = "jzazbz"
    cam16ucs = "cam16ucs"




class ScannerMethods(Enum):
    default = "default"
    frontier_sp3000 = "frontier_sp3000"
    frontier_sp500 = "frontier_sp500"


class FrontierRollSetups(Enum):
    off = "off"
    roll = "roll"


class FrontierContrasts(Enum):
    soft = "soft"
    standard = "standard"
    hard = "hard"


class FrontierSharpness(Enum):
    off = "off"
    low = "low"
    std = "std"
    high = "high"


class FrontierInputMatrices(Enum):
    auto = "auto"
    sp500_unit_3163563 = "sp500_unit_3163563"
    sp500_mean_3units = "sp500_mean_3units"
    fuji_generic_nega = "fuji_generic_nega"
    none = "none"


class FrontierOutputLuts(Enum):
    off = "off"
    fs3d_pd2srgb = "fs3d_pd2srgb"


class FrontierLookDomains(Enum):
    rgb = "rgb"
    cmy = "cmy"


class FrontierToneAdjust(Enum):
    standard = "standard"
    all_hard = "all_hard"
    all_soft = "all_soft"
    highlight_hard = "highlight_hard"
    highlight_soft = "highlight_soft"
    shadow_hard = "shadow_hard"
    shadow_soft = "shadow_soft"


class FrontierOutputSpaces(Enum):
    sRGB = "sRGB"
    AdobeRGB = "AdobeRGB"
