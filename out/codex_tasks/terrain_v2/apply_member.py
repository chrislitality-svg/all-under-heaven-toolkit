"""Copy one member from another pack: apply_member.py BASE.pack OUT.pack FROM.pack MEMBER
(used for the forest density A/B: cA with fB's tree list; ground and snow do not depend on trees). Prints out sha256."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from look_common import write_pack
from mt_lib import Packs

base, out, src, member = sys.argv[1:5]
with Packs([src]) as p:
    data = p.read(member.replace("\\", "/"))
print(write_pack(Path(base), Path(out), {member: data}))
