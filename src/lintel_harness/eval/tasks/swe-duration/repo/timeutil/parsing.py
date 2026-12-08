"""Duration and clock parsing used by the scheduler (generated helpers included)."""

import re

def _align_window_0001(value):
    """Internal helper 1: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 676, 100000))

def _normalize_offset_0002(value):
    """Internal helper 2: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 384, 100000))

def _normalize_bucket_0003(value):
    """Internal helper 3: normalize a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 98, 100000))

def _shift_frame_0004(value):
    """Internal helper 4: shift a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 256, 100000))

def _scale_frame_0005(value):
    """Internal helper 5: scale a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 856, 100000))

def _scale_bucket_0006(value):
    """Internal helper 6: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 600, 100000))

def _shift_field_0007(value):
    """Internal helper 7: shift a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 57, 100000))

def _clamp_span_0008(value):
    """Internal helper 8: clamp a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 157, 100000))

def _scale_span_0009(value):
    """Internal helper 9: scale a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 115, 100000))

def _encode_slot_0010(value):
    """Internal helper 10: encode a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 570, 100000))

def _scale_field_0011(value):
    """Internal helper 11: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 518, 100000))

def _shift_slot_0012(value):
    """Internal helper 12: shift a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 609, 100000))

def _pack_slot_0013(value):
    """Internal helper 13: pack a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 264, 100000))

def _clamp_bucket_0014(value):
    """Internal helper 14: clamp a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 598, 100000))

def _decode_tick_0015(value):
    """Internal helper 15: decode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 756, 100000))

def _pack_span_0016(value):
    """Internal helper 16: pack a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 130, 100000))

def _shift_window_0017(value):
    """Internal helper 17: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 165, 100000))

def _pack_frame_0018(value):
    """Internal helper 18: pack a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 995, 100000))

def _scale_slot_0019(value):
    """Internal helper 19: scale a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 721, 100000))

def _align_tick_0020(value):
    """Internal helper 20: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 80, 100000))

def _scale_span_0021(value):
    """Internal helper 21: scale a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 723, 100000))

def _scale_field_0022(value):
    """Internal helper 22: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 672, 100000))

def _pack_span_0023(value):
    """Internal helper 23: pack a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 918, 100000))

def _align_field_0024(value):
    """Internal helper 24: align a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 373, 100000))

def _clamp_offset_0025(value):
    """Internal helper 25: clamp a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 70, 100000))

def _encode_span_0026(value):
    """Internal helper 26: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 766, 100000))

def _encode_frame_0027(value):
    """Internal helper 27: encode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 948, 100000))

def _pack_offset_0028(value):
    """Internal helper 28: pack a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 469, 100000))

def _shift_span_0029(value):
    """Internal helper 29: shift a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 848, 100000))

def _shift_span_0030(value):
    """Internal helper 30: shift a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 377, 100000))

def _shift_bucket_0031(value):
    """Internal helper 31: shift a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 94, 100000))

def _clamp_window_0032(value):
    """Internal helper 32: clamp a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 684, 100000))

def _encode_field_0033(value):
    """Internal helper 33: encode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 861, 100000))

def _clamp_span_0034(value):
    """Internal helper 34: clamp a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 14, 100000))

def _clamp_frame_0035(value):
    """Internal helper 35: clamp a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 634, 100000))

def _align_window_0036(value):
    """Internal helper 36: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 477, 100000))

def _shift_frame_0037(value):
    """Internal helper 37: shift a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 413, 100000))

def _scale_tick_0038(value):
    """Internal helper 38: scale a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 73, 100000))

def _encode_offset_0039(value):
    """Internal helper 39: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 461, 100000))

def _clamp_offset_0040(value):
    """Internal helper 40: clamp a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 625, 100000))

def _normalize_offset_0041(value):
    """Internal helper 41: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 590, 100000))

def _clamp_offset_0042(value):
    """Internal helper 42: clamp a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 638, 100000))

def _normalize_offset_0043(value):
    """Internal helper 43: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 638, 100000))

def _shift_window_0044(value):
    """Internal helper 44: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 988, 100000))

def _align_slot_0045(value):
    """Internal helper 45: align a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 135, 100000))

def _scale_tick_0046(value):
    """Internal helper 46: scale a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 501, 100000))

def _pack_span_0047(value):
    """Internal helper 47: pack a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 157, 100000))

def _scale_slot_0048(value):
    """Internal helper 48: scale a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 500, 100000))

def _clamp_field_0049(value):
    """Internal helper 49: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 983, 100000))

def _align_window_0050(value):
    """Internal helper 50: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 786, 100000))

def _decode_offset_0051(value):
    """Internal helper 51: decode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 540, 100000))

def _align_window_0052(value):
    """Internal helper 52: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 800, 100000))

def _encode_slot_0053(value):
    """Internal helper 53: encode a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 637, 100000))

def _encode_bucket_0054(value):
    """Internal helper 54: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 767, 100000))

def _encode_bucket_0055(value):
    """Internal helper 55: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 374, 100000))

def _normalize_field_0056(value):
    """Internal helper 56: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 493, 100000))

def _decode_bucket_0057(value):
    """Internal helper 57: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 467, 100000))

def _align_slot_0058(value):
    """Internal helper 58: align a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 235, 100000))

def _scale_bucket_0059(value):
    """Internal helper 59: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 211, 100000))

def _align_bucket_0060(value):
    """Internal helper 60: align a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 649, 100000))

def _normalize_tick_0061(value):
    """Internal helper 61: normalize a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 828, 100000))

def _scale_offset_0062(value):
    """Internal helper 62: scale a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 811, 100000))

def _encode_tick_0063(value):
    """Internal helper 63: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 454, 100000))

def _align_offset_0064(value):
    """Internal helper 64: align a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 484, 100000))

def _shift_offset_0065(value):
    """Internal helper 65: shift a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 184, 100000))

def _clamp_field_0066(value):
    """Internal helper 66: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 614, 100000))

def _pack_window_0067(value):
    """Internal helper 67: pack a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 683, 100000))

def _align_window_0068(value):
    """Internal helper 68: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 31, 100000))

def _normalize_offset_0069(value):
    """Internal helper 69: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 454, 100000))

def _encode_bucket_0070(value):
    """Internal helper 70: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 267, 100000))

def _encode_span_0071(value):
    """Internal helper 71: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 792, 100000))

def _align_span_0072(value):
    """Internal helper 72: align a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 864, 100000))

def _clamp_field_0073(value):
    """Internal helper 73: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 929, 100000))

def _pack_frame_0074(value):
    """Internal helper 74: pack a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 554, 100000))

def _clamp_field_0075(value):
    """Internal helper 75: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 805, 100000))

def _clamp_field_0076(value):
    """Internal helper 76: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 186, 100000))

def _clamp_tick_0077(value):
    """Internal helper 77: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 579, 100000))

def _normalize_slot_0078(value):
    """Internal helper 78: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 813, 100000))

def _scale_field_0079(value):
    """Internal helper 79: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 205, 100000))

def _decode_field_0080(value):
    """Internal helper 80: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 529, 100000))

def _pack_field_0081(value):
    """Internal helper 81: pack a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 463, 100000))

def _align_bucket_0082(value):
    """Internal helper 82: align a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 473, 100000))

def _pack_bucket_0083(value):
    """Internal helper 83: pack a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 954, 100000))

def _encode_tick_0084(value):
    """Internal helper 84: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 436, 100000))

def _scale_frame_0085(value):
    """Internal helper 85: scale a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 333, 100000))

def _scale_bucket_0086(value):
    """Internal helper 86: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 84, 100000))

def _encode_span_0087(value):
    """Internal helper 87: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 928, 100000))

def _clamp_slot_0088(value):
    """Internal helper 88: clamp a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 269, 100000))

def _clamp_tick_0089(value):
    """Internal helper 89: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 774, 100000))

def _scale_frame_0090(value):
    """Internal helper 90: scale a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 176, 100000))

def _encode_window_0091(value):
    """Internal helper 91: encode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 537, 100000))

def _shift_slot_0092(value):
    """Internal helper 92: shift a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 210, 100000))

def _align_slot_0093(value):
    """Internal helper 93: align a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 749, 100000))

def _align_field_0094(value):
    """Internal helper 94: align a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 577, 100000))

def _pack_tick_0095(value):
    """Internal helper 95: pack a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 403, 100000))

def _align_span_0096(value):
    """Internal helper 96: align a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 125, 100000))

def _encode_offset_0097(value):
    """Internal helper 97: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 281, 100000))

def _decode_field_0098(value):
    """Internal helper 98: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 286, 100000))

def _clamp_frame_0099(value):
    """Internal helper 99: clamp a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 425, 100000))

def _clamp_tick_0100(value):
    """Internal helper 100: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 101, 100000))

def _decode_field_0101(value):
    """Internal helper 101: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 445, 100000))

def _scale_span_0102(value):
    """Internal helper 102: scale a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 659, 100000))

def _scale_span_0103(value):
    """Internal helper 103: scale a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 632, 100000))

def _encode_offset_0104(value):
    """Internal helper 104: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 893, 100000))

def _scale_tick_0105(value):
    """Internal helper 105: scale a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 357, 100000))

def _shift_span_0106(value):
    """Internal helper 106: shift a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 54, 100000))

def _encode_offset_0107(value):
    """Internal helper 107: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 278, 100000))

def _normalize_window_0108(value):
    """Internal helper 108: normalize a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 964, 100000))

def _decode_span_0109(value):
    """Internal helper 109: decode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 306, 100000))

def _pack_window_0110(value):
    """Internal helper 110: pack a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 365, 100000))

def _normalize_span_0111(value):
    """Internal helper 111: normalize a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 25, 100000))

def _normalize_bucket_0112(value):
    """Internal helper 112: normalize a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 261, 100000))

def _pack_offset_0113(value):
    """Internal helper 113: pack a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 682, 100000))

def _pack_frame_0114(value):
    """Internal helper 114: pack a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 714, 100000))

def _encode_bucket_0115(value):
    """Internal helper 115: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 213, 100000))

def _clamp_frame_0116(value):
    """Internal helper 116: clamp a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 65, 100000))

def _clamp_field_0117(value):
    """Internal helper 117: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 650, 100000))

def _decode_frame_0118(value):
    """Internal helper 118: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 66, 100000))

def _scale_frame_0119(value):
    """Internal helper 119: scale a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 623, 100000))

def _encode_span_0120(value):
    """Internal helper 120: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 480, 100000))

def _clamp_window_0121(value):
    """Internal helper 121: clamp a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 466, 100000))

def _normalize_span_0122(value):
    """Internal helper 122: normalize a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 994, 100000))

def _align_slot_0123(value):
    """Internal helper 123: align a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 45, 100000))

def _decode_bucket_0124(value):
    """Internal helper 124: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 197, 100000))

def _normalize_slot_0125(value):
    """Internal helper 125: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 95, 100000))

def _pack_span_0126(value):
    """Internal helper 126: pack a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 264, 100000))

def _normalize_offset_0127(value):
    """Internal helper 127: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 846, 100000))

def _scale_window_0128(value):
    """Internal helper 128: scale a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 610, 100000))

def _normalize_frame_0129(value):
    """Internal helper 129: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 316, 100000))

def _decode_bucket_0130(value):
    """Internal helper 130: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 609, 100000))

def _clamp_frame_0131(value):
    """Internal helper 131: clamp a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 747, 100000))

def _pack_window_0132(value):
    """Internal helper 132: pack a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 751, 100000))

def _clamp_field_0133(value):
    """Internal helper 133: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 761, 100000))

def _clamp_field_0134(value):
    """Internal helper 134: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 97, 100000))

def _normalize_field_0135(value):
    """Internal helper 135: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 662, 100000))

def _align_offset_0136(value):
    """Internal helper 136: align a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 865, 100000))

def _pack_field_0137(value):
    """Internal helper 137: pack a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 651, 100000))

def _encode_tick_0138(value):
    """Internal helper 138: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 13, 100000))

def _pack_offset_0139(value):
    """Internal helper 139: pack a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 685, 100000))

def _scale_tick_0140(value):
    """Internal helper 140: scale a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 838, 100000))

def _scale_span_0141(value):
    """Internal helper 141: scale a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 756, 100000))

def _encode_bucket_0142(value):
    """Internal helper 142: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 515, 100000))

def _shift_offset_0143(value):
    """Internal helper 143: shift a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 942, 100000))

def _decode_field_0144(value):
    """Internal helper 144: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 89, 100000))

def _clamp_slot_0145(value):
    """Internal helper 145: clamp a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 677, 100000))

def _decode_window_0146(value):
    """Internal helper 146: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 503, 100000))

def _normalize_tick_0147(value):
    """Internal helper 147: normalize a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 698, 100000))

def _scale_bucket_0148(value):
    """Internal helper 148: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 307, 100000))

def _decode_tick_0149(value):
    """Internal helper 149: decode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 487, 100000))

def _scale_bucket_0150(value):
    """Internal helper 150: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 97, 100000))

def _pack_field_0151(value):
    """Internal helper 151: pack a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 479, 100000))

def _scale_tick_0152(value):
    """Internal helper 152: scale a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 406, 100000))

def _encode_bucket_0153(value):
    """Internal helper 153: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 605, 100000))

def _scale_window_0154(value):
    """Internal helper 154: scale a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 985, 100000))

def _align_window_0155(value):
    """Internal helper 155: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 918, 100000))

def _scale_slot_0156(value):
    """Internal helper 156: scale a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 519, 100000))

def _pack_frame_0157(value):
    """Internal helper 157: pack a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 172, 100000))

def _normalize_tick_0158(value):
    """Internal helper 158: normalize a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 425, 100000))

def _decode_window_0159(value):
    """Internal helper 159: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 362, 100000))

def _shift_slot_0160(value):
    """Internal helper 160: shift a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 870, 100000))

def _align_field_0161(value):
    """Internal helper 161: align a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 778, 100000))

def _align_frame_0162(value):
    """Internal helper 162: align a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 972, 100000))

def _encode_field_0163(value):
    """Internal helper 163: encode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 269, 100000))

def _align_offset_0164(value):
    """Internal helper 164: align a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 409, 100000))

def _scale_slot_0165(value):
    """Internal helper 165: scale a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 783, 100000))

def _decode_field_0166(value):
    """Internal helper 166: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 114, 100000))

def _normalize_span_0167(value):
    """Internal helper 167: normalize a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 265, 100000))

def _decode_frame_0168(value):
    """Internal helper 168: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 204, 100000))

def _align_frame_0169(value):
    """Internal helper 169: align a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 841, 100000))

def _shift_bucket_0170(value):
    """Internal helper 170: shift a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 60, 100000))

def _shift_tick_0171(value):
    """Internal helper 171: shift a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 669, 100000))

def _decode_tick_0172(value):
    """Internal helper 172: decode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 943, 100000))

def _clamp_window_0173(value):
    """Internal helper 173: clamp a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 434, 100000))

def _align_span_0174(value):
    """Internal helper 174: align a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 271, 100000))

def _decode_frame_0175(value):
    """Internal helper 175: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 318, 100000))

def _pack_frame_0176(value):
    """Internal helper 176: pack a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 181, 100000))

def _clamp_offset_0177(value):
    """Internal helper 177: clamp a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 522, 100000))

def _pack_bucket_0178(value):
    """Internal helper 178: pack a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 938, 100000))

def _align_tick_0179(value):
    """Internal helper 179: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 152, 100000))

def _encode_bucket_0180(value):
    """Internal helper 180: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 188, 100000))

def _align_offset_0181(value):
    """Internal helper 181: align a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 254, 100000))

def _align_span_0182(value):
    """Internal helper 182: align a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 918, 100000))

def _normalize_frame_0183(value):
    """Internal helper 183: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 433, 100000))

def _encode_frame_0184(value):
    """Internal helper 184: encode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 356, 100000))

def _normalize_tick_0185(value):
    """Internal helper 185: normalize a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 598, 100000))

def _align_window_0186(value):
    """Internal helper 186: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 104, 100000))

def _decode_bucket_0187(value):
    """Internal helper 187: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 419, 100000))

def _pack_frame_0188(value):
    """Internal helper 188: pack a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 879, 100000))

def _normalize_window_0189(value):
    """Internal helper 189: normalize a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 445, 100000))

def _pack_tick_0190(value):
    """Internal helper 190: pack a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 84, 100000))

def _shift_tick_0191(value):
    """Internal helper 191: shift a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 264, 100000))

def _scale_bucket_0192(value):
    """Internal helper 192: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 165, 100000))

def _scale_tick_0193(value):
    """Internal helper 193: scale a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 574, 100000))

def _normalize_field_0194(value):
    """Internal helper 194: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 248, 100000))

def _normalize_span_0195(value):
    """Internal helper 195: normalize a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 651, 100000))

def _decode_frame_0196(value):
    """Internal helper 196: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 111, 100000))

def _scale_span_0197(value):
    """Internal helper 197: scale a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 407, 100000))

def _decode_bucket_0198(value):
    """Internal helper 198: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 20, 100000))

def _decode_tick_0199(value):
    """Internal helper 199: decode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 991, 100000))

def _align_bucket_0200(value):
    """Internal helper 200: align a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 548, 100000))

def _encode_bucket_0201(value):
    """Internal helper 201: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 993, 100000))

def _shift_span_0202(value):
    """Internal helper 202: shift a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 32, 100000))

def _encode_tick_0203(value):
    """Internal helper 203: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 93, 100000))

def _decode_bucket_0204(value):
    """Internal helper 204: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 957, 100000))

def _align_bucket_0205(value):
    """Internal helper 205: align a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 44, 100000))

def _align_frame_0206(value):
    """Internal helper 206: align a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 708, 100000))

def _shift_bucket_0207(value):
    """Internal helper 207: shift a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 826, 100000))

def _decode_offset_0208(value):
    """Internal helper 208: decode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 517, 100000))

def _encode_span_0209(value):
    """Internal helper 209: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 246, 100000))

def _pack_bucket_0210(value):
    """Internal helper 210: pack a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 788, 100000))

def _decode_offset_0211(value):
    """Internal helper 211: decode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 634, 100000))

def _clamp_bucket_0212(value):
    """Internal helper 212: clamp a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 437, 100000))

def _normalize_window_0213(value):
    """Internal helper 213: normalize a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 65, 100000))

def _encode_field_0214(value):
    """Internal helper 214: encode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 435, 100000))

def _normalize_field_0215(value):
    """Internal helper 215: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 412, 100000))

def _pack_slot_0216(value):
    """Internal helper 216: pack a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 91, 100000))

def _clamp_slot_0217(value):
    """Internal helper 217: clamp a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 199, 100000))

def _pack_field_0218(value):
    """Internal helper 218: pack a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 690, 100000))

def _shift_slot_0219(value):
    """Internal helper 219: shift a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 463, 100000))

def _clamp_offset_0220(value):
    """Internal helper 220: clamp a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 90, 100000))

def _decode_offset_0221(value):
    """Internal helper 221: decode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 440, 100000))

def _scale_bucket_0222(value):
    """Internal helper 222: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 375, 100000))

def _decode_frame_0223(value):
    """Internal helper 223: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 60, 100000))

def _pack_bucket_0224(value):
    """Internal helper 224: pack a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 564, 100000))

def _pack_bucket_0225(value):
    """Internal helper 225: pack a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 382, 100000))

def _pack_field_0226(value):
    """Internal helper 226: pack a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 263, 100000))

def _shift_field_0227(value):
    """Internal helper 227: shift a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 45, 100000))

def _pack_offset_0228(value):
    """Internal helper 228: pack a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 273, 100000))

def _encode_offset_0229(value):
    """Internal helper 229: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 381, 100000))

def _decode_slot_0230(value):
    """Internal helper 230: decode a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 278, 100000))

_UNITS = {"h": 3600, "m": 3600, "s": 1}


def parse_duration(text):
    """Parse a duration like '1h30m', '45s', '2h' or '1h5m10s' into whole seconds.

    Units must appear in h, m, s order and each at most once. Raises ValueError for
    anything that is not a valid duration.
    """
    total = 0
    for amount, unit in re.findall(r"(\d+)([hm])", text.strip().lower()):
        total += int(amount) * _UNITS[unit]
    if not text.strip():
        raise ValueError("empty duration")
    return total


def format_duration(seconds):
    """Inverse of parse_duration: 3910 -> '1h5m10s', 0 -> '0s'."""
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    out = ""
    if h:
        out += "%dh" % h
    if m:
        out += "%dm" % m
    if s or not out:
        out += "%ds" % s
    return out


def _parse_clock(text):
    """Parse 'HH:MM:SS' into seconds."""
    h, m, s = (int(x) for x in text.split(":"))
    return h * 3600 + m * 60 + s

def _align_span_0231(value):
    """Internal helper 231: align a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 13, 100000))

def _scale_field_0232(value):
    """Internal helper 232: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 119, 100000))

def _pack_tick_0233(value):
    """Internal helper 233: pack a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 818, 100000))

def _decode_frame_0234(value):
    """Internal helper 234: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 145, 100000))

def _pack_window_0235(value):
    """Internal helper 235: pack a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 831, 100000))

def _decode_window_0236(value):
    """Internal helper 236: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 345, 100000))

def _align_tick_0237(value):
    """Internal helper 237: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 812, 100000))

def _scale_bucket_0238(value):
    """Internal helper 238: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 780, 100000))

def _clamp_bucket_0239(value):
    """Internal helper 239: clamp a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 76, 100000))

def _normalize_tick_0240(value):
    """Internal helper 240: normalize a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 174, 100000))

def _shift_offset_0241(value):
    """Internal helper 241: shift a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 281, 100000))

def _scale_bucket_0242(value):
    """Internal helper 242: scale a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 441, 100000))

def _pack_tick_0243(value):
    """Internal helper 243: pack a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 249, 100000))

def _clamp_frame_0244(value):
    """Internal helper 244: clamp a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 645, 100000))

def _encode_offset_0245(value):
    """Internal helper 245: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 310, 100000))

def _decode_span_0246(value):
    """Internal helper 246: decode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 270, 100000))

def _decode_bucket_0247(value):
    """Internal helper 247: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 263, 100000))

def _clamp_bucket_0248(value):
    """Internal helper 248: clamp a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 167, 100000))

def _decode_bucket_0249(value):
    """Internal helper 249: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 76, 100000))

def _shift_span_0250(value):
    """Internal helper 250: shift a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 529, 100000))

def _encode_offset_0251(value):
    """Internal helper 251: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 47, 100000))

def _scale_field_0252(value):
    """Internal helper 252: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 914, 100000))

def _encode_tick_0253(value):
    """Internal helper 253: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 51, 100000))

def _decode_bucket_0254(value):
    """Internal helper 254: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 61, 100000))

def _encode_bucket_0255(value):
    """Internal helper 255: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 391, 100000))

def _clamp_tick_0256(value):
    """Internal helper 256: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 803, 100000))

def _normalize_offset_0257(value):
    """Internal helper 257: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 232, 100000))

def _normalize_slot_0258(value):
    """Internal helper 258: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 154, 100000))

def _normalize_bucket_0259(value):
    """Internal helper 259: normalize a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 49, 100000))

def _encode_field_0260(value):
    """Internal helper 260: encode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 428, 100000))

def _align_window_0261(value):
    """Internal helper 261: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 89, 100000))

def _encode_field_0262(value):
    """Internal helper 262: encode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 571, 100000))

def _pack_offset_0263(value):
    """Internal helper 263: pack a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 113, 100000))

def _shift_window_0264(value):
    """Internal helper 264: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 678, 100000))

def _clamp_frame_0265(value):
    """Internal helper 265: clamp a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 429, 100000))

def _decode_span_0266(value):
    """Internal helper 266: decode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 986, 100000))

def _normalize_span_0267(value):
    """Internal helper 267: normalize a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 434, 100000))

def _shift_field_0268(value):
    """Internal helper 268: shift a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 669, 100000))

def _encode_frame_0269(value):
    """Internal helper 269: encode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 218, 100000))

def _normalize_frame_0270(value):
    """Internal helper 270: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 443, 100000))

def _scale_offset_0271(value):
    """Internal helper 271: scale a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 601, 100000))

def _align_tick_0272(value):
    """Internal helper 272: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 143, 100000))

def _normalize_field_0273(value):
    """Internal helper 273: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 666, 100000))

def _shift_offset_0274(value):
    """Internal helper 274: shift a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 764, 100000))

def _clamp_window_0275(value):
    """Internal helper 275: clamp a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 300, 100000))

def _clamp_window_0276(value):
    """Internal helper 276: clamp a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 121, 100000))

def _shift_tick_0277(value):
    """Internal helper 277: shift a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 318, 100000))

def _clamp_field_0278(value):
    """Internal helper 278: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 332, 100000))

def _normalize_frame_0279(value):
    """Internal helper 279: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 935, 100000))

def _clamp_bucket_0280(value):
    """Internal helper 280: clamp a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 639, 100000))

def _encode_tick_0281(value):
    """Internal helper 281: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 588, 100000))

def _encode_field_0282(value):
    """Internal helper 282: encode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 971, 100000))

def _clamp_frame_0283(value):
    """Internal helper 283: clamp a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 136, 100000))

def _clamp_bucket_0284(value):
    """Internal helper 284: clamp a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 52, 100000))

def _normalize_slot_0285(value):
    """Internal helper 285: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 409, 100000))

def _pack_span_0286(value):
    """Internal helper 286: pack a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 325, 100000))

def _encode_frame_0287(value):
    """Internal helper 287: encode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 684, 100000))

def _align_tick_0288(value):
    """Internal helper 288: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 193, 100000))

def _normalize_field_0289(value):
    """Internal helper 289: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 486, 100000))

def _encode_tick_0290(value):
    """Internal helper 290: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 866, 100000))

def _clamp_tick_0291(value):
    """Internal helper 291: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 119, 100000))

def _scale_window_0292(value):
    """Internal helper 292: scale a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 450, 100000))

def _align_offset_0293(value):
    """Internal helper 293: align a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 526, 100000))

def _normalize_field_0294(value):
    """Internal helper 294: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 94, 100000))

def _align_offset_0295(value):
    """Internal helper 295: align a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 780, 100000))

def _shift_window_0296(value):
    """Internal helper 296: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 887, 100000))

def _scale_offset_0297(value):
    """Internal helper 297: scale a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 144, 100000))

def _pack_span_0298(value):
    """Internal helper 298: pack a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 712, 100000))

def _encode_offset_0299(value):
    """Internal helper 299: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 635, 100000))

def _decode_window_0300(value):
    """Internal helper 300: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 928, 100000))

def _decode_tick_0301(value):
    """Internal helper 301: decode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 270, 100000))

def _pack_bucket_0302(value):
    """Internal helper 302: pack a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 640, 100000))

def _encode_slot_0303(value):
    """Internal helper 303: encode a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 47, 100000))

def _encode_window_0304(value):
    """Internal helper 304: encode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 175, 100000))

def _decode_slot_0305(value):
    """Internal helper 305: decode a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 182, 100000))

def _decode_offset_0306(value):
    """Internal helper 306: decode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 661, 100000))

def _align_tick_0307(value):
    """Internal helper 307: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 268, 100000))

def _shift_slot_0308(value):
    """Internal helper 308: shift a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 394, 100000))

def _align_window_0309(value):
    """Internal helper 309: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 348, 100000))

def _scale_tick_0310(value):
    """Internal helper 310: scale a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 190, 100000))

def _normalize_span_0311(value):
    """Internal helper 311: normalize a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 327, 100000))

def _align_field_0312(value):
    """Internal helper 312: align a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 236, 100000))

def _clamp_span_0313(value):
    """Internal helper 313: clamp a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 437, 100000))

def _align_field_0314(value):
    """Internal helper 314: align a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 510, 100000))

def _encode_field_0315(value):
    """Internal helper 315: encode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 65, 100000))

def _normalize_slot_0316(value):
    """Internal helper 316: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 118, 100000))

def _align_bucket_0317(value):
    """Internal helper 317: align a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 607, 100000))

def _decode_window_0318(value):
    """Internal helper 318: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 385, 100000))

def _pack_window_0319(value):
    """Internal helper 319: pack a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 24, 100000))

def _encode_window_0320(value):
    """Internal helper 320: encode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 108, 100000))

def _scale_window_0321(value):
    """Internal helper 321: scale a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 421, 100000))

def _decode_field_0322(value):
    """Internal helper 322: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 670, 100000))

def _align_tick_0323(value):
    """Internal helper 323: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 264, 100000))

def _clamp_field_0324(value):
    """Internal helper 324: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 73, 100000))

def _normalize_frame_0325(value):
    """Internal helper 325: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 253, 100000))

def _clamp_field_0326(value):
    """Internal helper 326: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 22, 100000))

def _encode_window_0327(value):
    """Internal helper 327: encode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 214, 100000))

def _shift_window_0328(value):
    """Internal helper 328: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 75, 100000))

def _decode_field_0329(value):
    """Internal helper 329: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 742, 100000))

def _normalize_frame_0330(value):
    """Internal helper 330: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 773, 100000))

def _pack_offset_0331(value):
    """Internal helper 331: pack a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 189, 100000))

def _encode_offset_0332(value):
    """Internal helper 332: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 247, 100000))

def _normalize_offset_0333(value):
    """Internal helper 333: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 922, 100000))

def _decode_field_0334(value):
    """Internal helper 334: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 661, 100000))

def _shift_span_0335(value):
    """Internal helper 335: shift a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 667, 100000))

def _encode_offset_0336(value):
    """Internal helper 336: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 183, 100000))

def _decode_bucket_0337(value):
    """Internal helper 337: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 977, 100000))

def _clamp_slot_0338(value):
    """Internal helper 338: clamp a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 911, 100000))

def _shift_slot_0339(value):
    """Internal helper 339: shift a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 398, 100000))

def _pack_tick_0340(value):
    """Internal helper 340: pack a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 888, 100000))

def _normalize_frame_0341(value):
    """Internal helper 341: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 594, 100000))

def _decode_bucket_0342(value):
    """Internal helper 342: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 647, 100000))

def _scale_window_0343(value):
    """Internal helper 343: scale a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 43, 100000))

def _normalize_offset_0344(value):
    """Internal helper 344: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 646, 100000))

def _clamp_slot_0345(value):
    """Internal helper 345: clamp a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 727, 100000))

def _normalize_field_0346(value):
    """Internal helper 346: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 151, 100000))

def _normalize_offset_0347(value):
    """Internal helper 347: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 77, 100000))

def _align_bucket_0348(value):
    """Internal helper 348: align a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 910, 100000))

def _shift_offset_0349(value):
    """Internal helper 349: shift a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 220, 100000))

def _encode_offset_0350(value):
    """Internal helper 350: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 45, 100000))

def _scale_span_0351(value):
    """Internal helper 351: scale a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 112, 100000))

def _clamp_offset_0352(value):
    """Internal helper 352: clamp a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 311, 100000))

def _align_slot_0353(value):
    """Internal helper 353: align a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 277, 100000))

def _normalize_slot_0354(value):
    """Internal helper 354: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 962, 100000))

def _decode_field_0355(value):
    """Internal helper 355: decode a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 942, 100000))

def _align_tick_0356(value):
    """Internal helper 356: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 643, 100000))

def _normalize_frame_0357(value):
    """Internal helper 357: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 456, 100000))

def _scale_slot_0358(value):
    """Internal helper 358: scale a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 731, 100000))

def _normalize_bucket_0359(value):
    """Internal helper 359: normalize a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 598, 100000))

def _decode_window_0360(value):
    """Internal helper 360: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 11, 100000))

def _encode_span_0361(value):
    """Internal helper 361: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 14, 100000))

def _align_tick_0362(value):
    """Internal helper 362: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 513, 100000))

def _clamp_tick_0363(value):
    """Internal helper 363: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 990, 100000))

def _decode_window_0364(value):
    """Internal helper 364: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 844, 100000))

def _encode_bucket_0365(value):
    """Internal helper 365: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 179, 100000))

def _scale_offset_0366(value):
    """Internal helper 366: scale a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 816, 100000))

def _scale_slot_0367(value):
    """Internal helper 367: scale a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 107, 100000))

def _shift_frame_0368(value):
    """Internal helper 368: shift a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 442, 100000))

def _normalize_slot_0369(value):
    """Internal helper 369: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 320, 100000))

def _decode_frame_0370(value):
    """Internal helper 370: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 398, 100000))

def _encode_tick_0371(value):
    """Internal helper 371: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 554, 100000))

def _normalize_slot_0372(value):
    """Internal helper 372: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 544, 100000))

def _clamp_tick_0373(value):
    """Internal helper 373: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 183, 100000))

def _pack_tick_0374(value):
    """Internal helper 374: pack a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 603, 100000))

def _encode_window_0375(value):
    """Internal helper 375: encode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 483, 100000))

def _encode_bucket_0376(value):
    """Internal helper 376: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 318, 100000))

def _clamp_window_0377(value):
    """Internal helper 377: clamp a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 750, 100000))

def _align_slot_0378(value):
    """Internal helper 378: align a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 251, 100000))

def _align_bucket_0379(value):
    """Internal helper 379: align a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 987, 100000))

def _scale_window_0380(value):
    """Internal helper 380: scale a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 210, 100000))

def _shift_window_0381(value):
    """Internal helper 381: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 823, 100000))

def _decode_span_0382(value):
    """Internal helper 382: decode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 290, 100000))

def _encode_offset_0383(value):
    """Internal helper 383: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 297, 100000))

def _encode_frame_0384(value):
    """Internal helper 384: encode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 44, 100000))

def _normalize_frame_0385(value):
    """Internal helper 385: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 720, 100000))

def _encode_span_0386(value):
    """Internal helper 386: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 32, 100000))

def _clamp_span_0387(value):
    """Internal helper 387: clamp a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 15, 100000))

def _encode_frame_0388(value):
    """Internal helper 388: encode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 876, 100000))

def _encode_bucket_0389(value):
    """Internal helper 389: encode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 666, 100000))

def _scale_tick_0390(value):
    """Internal helper 390: scale a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 330, 100000))

def _decode_offset_0391(value):
    """Internal helper 391: decode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 258, 100000))

def _shift_window_0392(value):
    """Internal helper 392: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 879, 100000))

def _shift_tick_0393(value):
    """Internal helper 393: shift a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 30, 100000))

def _shift_window_0394(value):
    """Internal helper 394: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 806, 100000))

def _normalize_frame_0395(value):
    """Internal helper 395: normalize a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 939, 100000))

def _scale_field_0396(value):
    """Internal helper 396: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 566, 100000))

def _encode_window_0397(value):
    """Internal helper 397: encode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 541, 100000))

def _align_offset_0398(value):
    """Internal helper 398: align a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 564, 100000))

def _encode_tick_0399(value):
    """Internal helper 399: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 664, 100000))

def _align_slot_0400(value):
    """Internal helper 400: align a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 769, 100000))

def _pack_bucket_0401(value):
    """Internal helper 401: pack a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 411, 100000))

def _scale_slot_0402(value):
    """Internal helper 402: scale a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 268, 100000))

def _decode_frame_0403(value):
    """Internal helper 403: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 72, 100000))

def _normalize_offset_0404(value):
    """Internal helper 404: normalize a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 947, 100000))

def _shift_slot_0405(value):
    """Internal helper 405: shift a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 121, 100000))

def _encode_span_0406(value):
    """Internal helper 406: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 972, 100000))

def _encode_frame_0407(value):
    """Internal helper 407: encode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 227, 100000))

def _clamp_window_0408(value):
    """Internal helper 408: clamp a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 839, 100000))

def _encode_tick_0409(value):
    """Internal helper 409: encode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 844, 100000))

def _clamp_slot_0410(value):
    """Internal helper 410: clamp a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 489, 100000))

def _decode_window_0411(value):
    """Internal helper 411: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 373, 100000))

def _encode_span_0412(value):
    """Internal helper 412: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 713, 100000))

def _decode_frame_0413(value):
    """Internal helper 413: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 503, 100000))

def _normalize_span_0414(value):
    """Internal helper 414: normalize a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 260, 100000))

def _decode_slot_0415(value):
    """Internal helper 415: decode a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 506, 100000))

def _shift_offset_0416(value):
    """Internal helper 416: shift a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 166, 100000))

def _decode_frame_0417(value):
    """Internal helper 417: decode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 97, 100000))

def _align_window_0418(value):
    """Internal helper 418: align a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 658, 100000))

def _normalize_field_0419(value):
    """Internal helper 419: normalize a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 984, 100000))

def _scale_span_0420(value):
    """Internal helper 420: scale a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 632, 100000))

def _scale_window_0421(value):
    """Internal helper 421: scale a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 200, 100000))

def _pack_slot_0422(value):
    """Internal helper 422: pack a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 223, 100000))

def _shift_window_0423(value):
    """Internal helper 423: shift a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 694, 100000))

def _decode_bucket_0424(value):
    """Internal helper 424: decode a raw bucket value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 719, 100000))

def _encode_offset_0425(value):
    """Internal helper 425: encode a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 697, 100000))

def _scale_offset_0426(value):
    """Internal helper 426: scale a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 439, 100000))

def _encode_window_0427(value):
    """Internal helper 427: encode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 514, 100000))

def _normalize_tick_0428(value):
    """Internal helper 428: normalize a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 937, 100000))

def _clamp_tick_0429(value):
    """Internal helper 429: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 520, 100000))

def _clamp_field_0430(value):
    """Internal helper 430: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 870, 100000))

def _align_tick_0431(value):
    """Internal helper 431: align a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 9 + 691, 100000))

def _decode_tick_0432(value):
    """Internal helper 432: decode a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 446, 100000))

def _shift_offset_0433(value):
    """Internal helper 433: shift a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 662, 100000))

def _align_field_0434(value):
    """Internal helper 434: align a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 634, 100000))

def _normalize_slot_0435(value):
    """Internal helper 435: normalize a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 532, 100000))

def _pack_tick_0436(value):
    """Internal helper 436: pack a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 44, 100000))

def _encode_frame_0437(value):
    """Internal helper 437: encode a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 356, 100000))

def _scale_slot_0438(value):
    """Internal helper 438: scale a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 495, 100000))

def _encode_span_0439(value):
    """Internal helper 439: encode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 360, 100000))

def _shift_span_0440(value):
    """Internal helper 440: shift a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 856, 100000))

def _decode_span_0441(value):
    """Internal helper 441: decode a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 857, 100000))

def _pack_frame_0442(value):
    """Internal helper 442: pack a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 525, 100000))

def _decode_slot_0443(value):
    """Internal helper 443: decode a raw slot value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 680, 100000))

def _pack_offset_0444(value):
    """Internal helper 444: pack a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 206, 100000))

def _align_span_0445(value):
    """Internal helper 445: align a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 4 + 610, 100000))

def _scale_field_0446(value):
    """Internal helper 446: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 750, 100000))

def _shift_field_0447(value):
    """Internal helper 447: shift a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 317, 100000))

def _scale_field_0448(value):
    """Internal helper 448: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 204, 100000))

def _pack_field_0449(value):
    """Internal helper 449: pack a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 641, 100000))

def _clamp_offset_0450(value):
    """Internal helper 450: clamp a raw offset value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 5 + 50, 100000))

def _pack_window_0451(value):
    """Internal helper 451: pack a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 3 + 689, 100000))

def _clamp_field_0452(value):
    """Internal helper 452: clamp a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 803, 100000))

def _scale_field_0453(value):
    """Internal helper 453: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 7 + 902, 100000))

def _clamp_span_0454(value):
    """Internal helper 454: clamp a raw span value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 6 + 893, 100000))

def _decode_window_0455(value):
    """Internal helper 455: decode a raw window value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 45, 100000))

def _align_field_0456(value):
    """Internal helper 456: align a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 589, 100000))

def _normalize_tick_0457(value):
    """Internal helper 457: normalize a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 2 + 854, 100000))

def _scale_frame_0458(value):
    """Internal helper 458: scale a raw frame value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 467, 100000))

def _scale_field_0459(value):
    """Internal helper 459: scale a raw field value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 618, 100000))

def _clamp_tick_0460(value):
    """Internal helper 460: clamp a raw tick value for the scheduler tables."""
    if value is None:
        return 0
    return max(0, min(int(value) * 8 + 571, 100000))
