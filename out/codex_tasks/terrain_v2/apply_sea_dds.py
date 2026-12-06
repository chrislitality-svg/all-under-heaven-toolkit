"""Put a sea-colour DDS delta into a pack: apply_sea_dds.py BASE.pack OUT.pack DELTA.dds
Only terrain\\campaigns\\xiyu_attila_map\\lf_sea_colour.dds changes; prints the out sha256."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from look_common import SEA_DDS, write_pack

base, out, dds = map(Path, sys.argv[1:4])
print(write_pack(base, out, {SEA_DDS: dds.read_bytes()}))
