"""Read-only reader for CAIME map.hex files (Rome II / Attila / Thrones, 16-byte hex records).

Layout follows CAIME/Classes/MapHex/MapHexFile.cs, CampaignMapToolkit main branch,
commit 20a83512 (2026-10-01). Python 3.8+, standard library only.
"""
import struct

LAYER_IDS = {  # CAIME/Models/Editor/Layer.cs
    0: 'Impassable', 1: 'TradeRoutes', 2: 'Roads', 3: 'TownSlots', 4: 'TownSprawl',
    5: 'Bridges', 6: 'Rivers', 7: 'Beaches', 8: 'RegionBorders', 9: 'Regions',
    10: 'Attritions', 11: 'Climates', 12: 'GroundTypes', 13: 'Restrictions', 14: 'AreasOfInterest'}


class MapHex:
    def __init__(self, path):
        d = open(path, 'rb').read()
        self._d = d
        p = [0]

        def i32():
            v = struct.unpack_from('<i', d, p[0])[0]; p[0] += 4; return v

        def u32():
            v = struct.unpack_from('<I', d, p[0])[0]; p[0] += 4; return v

        def s():
            n = i32(); v = d[p[0]:p[0] + n].decode('ascii'); p[0] += n; return v

        def sarr():
            return [s() for _ in range(i32())]

        def iarr():
            n = i32(); p[0] += 4 * n

        self.major, self.minor = i32(), i32()
        if self.minor >= 0x12:
            p[0] += 8  # timestamp
        self.game, self.campaign = s(), s()
        if self.game == 'phar' and self.minor == 0x14:
            raise ValueError('Pharaoh Dynasties layout is not supported by this reader')
        self.land_regions, self.sea_regions = sarr(), sarr()
        self.land_ground, self.sea_ground = sarr(), sarr()
        self.climates, self.attritions = sarr(), sarr()
        self.areas_of_interest = sarr() if self.minor in (0x13, 0x14) else []
        if self.minor in (0x12, 0x14):
            for _ in range(i32()):
                s(); u32()
        iarr(); iarr()  # land / sea colours
        self.width, self.height = u32(), u32()
        if self.minor == 0x0D:
            raise ValueError('8-byte record maps (minor 0x0D) are not supported by this reader')
        self._hs = p[0]
        self.capacity = self.width * self.height

    @property
    def regions(self):
        return self.land_regions + self.sea_regions

    def raw(self, index):
        o = self._hs + 16 * index
        return self._d[o:o + 16]

    def decode(self, index):
        b = self.raw(index)
        return {
            'sea': (b[0] & 3) == 1,
            'region': ((b[1] << 5) | (b[0] >> 3)) - 1,
            'passable': (b[2] & 0b1000) == 0,
            'slot': (b[2] >> 4) - 1,
            'sprawl': (b[3] & 1) == 1,
            'ground': (((b[6] & 0b111) << 4) | (b[5] >> 4)) - 1,
            'attrition': (b[6] >> 3) - 1,
            'climate': (b[7] >> 1) - 1,
        }

    def expected_layer_value(self, index, layer_id):
        """Value CAIME's binary layer export writes for this hex (LayerToImageExporter.cs).
        Returns bytes; None for layers this reader does not model."""
        h = self.decode(index)
        if layer_id == 0:
            return bytes([1 if h['passable'] else 0])
        if layer_id == 9:
            v = h['region'] + 1
            return bytes([(v << 3) & 0xFF, (v >> 5) & 0xFF])
        if layer_id == 3:
            return bytes([h['slot'] + 1])
        if layer_id == 4:
            return bytes([1 if h['sprawl'] else 0])
        if layer_id == 12:
            return bytes([h['ground'] + 1])
        if layer_id == 11:
            return bytes([h['climate'] + 1])
        if layer_id == 10:
            return bytes([h['attrition'] + 1])
        return None
