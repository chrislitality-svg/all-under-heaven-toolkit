"""Audit reciprocal road chains, river channels and the checked-in fleet gate."""
from collections import Counter, deque
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from audit_data import *

from road_art_gate import road_graph
import hlp

PORTS = load(PORTS_SCRIPT/'ports_m14.json')
JK = ('att_reg_yangzhou_jiankang', 'att_reg_yangzhou_jingkou')


def grow(m, points, count):
    points = set(points)
    for _ in range(count):
        points |= {p for q in points for p in m.neighbors(q)}
    return points


def path(sources, goals, expand, accept=lambda _: True):
    prev = dict.fromkeys(p for p in sorted(sources) if accept(p))
    queue = deque(prev)
    while queue:
        p = queue.popleft()
        if p in goals:
            result = [p]
            while prev[p] is not None:
                p = prev[p]
                result.append(p)
            return result[::-1]
        for q in expand(p):
            if q not in prev and accept(q):
                prev[q] = p
                queue.append(q)
    return []


def borders(m, east):
    outcome = set()
    reg = m.s.region
    eligible = np.isin(reg, list(east))
    # Take directions 0,1,2 only, to see each physical border at least once.
    for parity in range(2):
        for dc,dr in pp.DIRS[parity][:3]:
            q = np.arange(parity, m.w-dc, 2)
            r = np.arange(max(0,-dr), min(m.h,m.h-dr))
            a,b = reg[np.ix_(r,q)], reg[np.ix_(r+dr,q+dc)]
            mask = (a != b) & eligible[np.ix_(r,q)] & eligible[np.ix_(r+dr,q+dc)]
            pairs = np.unique(np.sort(np.column_stack((a[mask], b[mask])), axis=1), axis=0)
            outcome.update(tuple(sorted((m.s.keys[i], m.s.keys[j]))) for i,j in pairs)
    return outcome


def road(m):
    graph = road_graph(m.grid, EAST, m.w)
    active = {p for p in graph if graph[p]}
    towns = {key:p for key,p in m.towns.items() if p[0] >= EAST}
    towns_id = {m.s.keys.index(key): key for key in towns}
    physical = borders(m, towns_id)
    fords = {tuple(sorted((name,towns_id[i]))) for name in towns
             for _,nodes in m.records[name].kids()[13].groups
             for i in (nodes[0].value,) if i in towns_id and towns_id[i] != name}
    seeds = {}
    for k,p in towns.items():
        footprint = m.footprint(k)
        # Require a connected chain to actually touch the developed city.
        seeds[k] = {q for q in footprint if m.region(q) == k} & active
    results = {}
    for pair in sorted(physical | fords | {tuple(sorted(CAPITALS))}):
        a,b = pair
        local = path(seeds[a], seeds[b], graph.__getitem__, lambda p:m.region(p) in pair)
        remote = local or path(seeds[a], seeds[b], graph.__getitem__)
        results['|'.join(pair)] = dict(a=a, b=b, a_hex=towns[a], b_hex=towns[b],
                                       border=pair in physical, ford=pair in fords,
                                       ppd_pair=pair in m.road_pairs,
                                       road_local=len(local)-1 if local else None,
                                       road_any=len(remote)-1 if remote else None,
                                       route=remote, approach_a=len(seeds[a]), approach_b=len(seeds[b]))
    a,b = CAPITALS
    key = '|'.join(sorted(CAPITALS))
    accept = lambda p: m.s.ppd[p[1],p[0]] not in (1,8,2) and inside(*p,(1640,435,1700,481))
    walk = path([m.towns[a]], {m.towns[b]}, m.edges, accept)
    results[key]['walking'] = walk
    results[key]['approach_a_points'] = sorted(seeds[results[key]['a']])
    results[key]['approach_b_points'] = sorted(seeds[results[key]['b']])
    results[key]['border_roads'] = [[p,q] for p in active for q in graph[p]
                                  if m.region(p)==a and m.region(q)==b]
    print(m.label, 'capitals',len(towns),'adjacent',len(physical), 'ford', len(fords),
          'road_local',sum(v['road_local'] is not None for v in results.values()),
          'road_any',sum(v['road_any'] is not None for v in results.values()),
          'PPD directs',sum(v['ppd_pair'] for v in results.values()), 'road table', m.road_sha[:12])
    return results, graph


def local_channel(m):
    west = {(q,r) for r in range(377,402) for q in range(1678,1683)}
    east = {(q,r) for r in range(381,406) for q in range(1711,1716)}
    port_seeds = [grow(m, map(tuple, PORTS[k]['pos'] + PORTS[k]['area']),2) for k in JK]
    berths = [{m.berth(k)} for k in JK]
    visible = m.visible()

    def nav(p, include_river=False):
        return inside(*p,MOUTH) and m.s.ppd[p[1],p[0]] in (NAV if include_river else NAV[:2])

    check = {}
    for label, a,b in (('upstream_to_downstream', west, east),('port_to_port',*port_seeds),
                      ('exact_berth_to_berth',*berths)):
        results = {}
        for mode, exp, accept in (
            ('sea_neighbours',m.neighbors,lambda p:nav(p)),
            ('sea_and_river_neighbours',m.neighbors,lambda p:nav(p,True)),
            ('sea_ppd_edges',m.edges,lambda p:nav(p)),
            ('sea_and_river_ppd_edges',m.edges,lambda p:nav(p,True)),
            ('visible_sea_ppd_edges',m.edges,lambda p:nav(p) and visible[p[1],p[0]]),
        ):
            ab=path(a,b,exp,accept)
            ba=path(b,a,exp,accept)
            results[mode] = {'ab':ab, 'ba':ba}
        check[label] = results
    dry_gap=(1684,392)
    gap_open=lambda p:nav(p) and (p==dry_gap or visible[p[1],p[0]])
    check['exact_berth_to_berth']['visible_if_gap_open']={
        'ab':path(*berths,m.edges,gap_open),'ba':path(*reversed(berths),m.edges,gap_open),
    }
    xs = (1678,1682,1687,1689,1691,1693,1697,1699,1701,1703,1707,1713,1715,1720)
    q0,r0,q1,r1=MOUTH
    check['sections']={q:[(r,int(m.s.ppd[r,q]),int(visible[r,q])) for r in range(r0,r1)
                            if m.s.ppd[r,q] in NAV] for q in xs}
    print(m.label, 'packed 建康/京口 berths',[m.berth(k) for k in JK])
    print(m.label, 'channel', {k:{n:(len(v['ab'])-1 if v['ab'] else None) for n,v in t.items()}
                              for k,t in check.items() if k!='sections'})
    return check


def hlp_nodes(m):
    with NamedTemporaryFile(dir=EVID, suffix='.esf') as tmp:
        tmp.write(m.read('hlp_data.esf'))
        tmp.flush()
        return {n['id']:n for n in hlp.parse_leaves(hlp.read_file(tmp.name)[1]).nodes}


def fleet(candidate, base):
    source = PORTS_SCRIPT/'fleet15.py'
    sys.path.insert(0,str(PORTS_SCRIPT))
    import coastlib as cl
    cl.hex_types = lambda label:candidate.s.ppd
    cl.wet_mask = lambda label:np.pad((candidate if label==candidate.label else base).wet()[::-1], ((2,0),(0,0)))
    body=source.read_text()
    # Hoist the identical open-sea target set out of the per-port loop.
    target='set(zip(*np.nonzero(core.T)))'
    body=body.replace(target, 'core_targets').replace('unreach = []', 'core_targets = '+target+'\nunreach = []')
    ns={'__name__':'__main__','__file__':str(source)}
    sys.argv=[str(source),candidate.label,'--vs',base.label]
    original=Path.cwd()
    try:
        os.chdir(PORTS_SCRIPT)
        try:
            exec(compile(body,str(source),'exec'),ns)
        except SystemExit as verdict:
            code=verdict.code
    finally:
        os.chdir(original)
    rows=[]
    for a,b in ns['pairs']:
        sa,sb=ns['cells'](a),ns['cells'](b)
        bfs=ns['bfs']
        base_sea=np.isin(base.s.ppd, (1,8))
        def cells_for(k, mask):
            return {p for p in grow(base,map(tuple,PORTS[k]['pos']+PORTS[k]['area']),2) if mask[p[1],p[0]]}
        sb0,sb1=(cells_for(k,base_sea) for k in (a,b))
        rows.append(dict(a=a,b=b,named=(a,b) in ns['NAMED'],
                         V3_ppd=bfs(sa,sb,ns['sea']),V3_visible=bfs(sa,sb,ns['okv']),
                         Tu_ppd=bfs(sb0,sb1,base_sea),Tu_visible=bfs(sb0,sb1,base_sea & ns['cur'])))
    write_csv(EVID/'fleet_pairs.csv',rows)
    a,b=(ns['cells'](k) for k in JK)
    print('FLEET15 explicit 建康–京口:',ns['bfs'](a,b,ns['sea'] & ns['cur']),'->',ns['bfs'](a,b,ns['okv']))
    return code


def packed_named_routes(maps):
    """Recover named pair endpoints from the actual candidate map_data berths."""
    j=(('att_reg_yangzhou_wujun','att_reg_kuaiji_kuaiji'),
       ('att_reg_yangzhou_wujun','att_reg_guangling_huaiyin'))
    rows=[]
    for version,m in maps.items():
        visible=m.visible()
        for a,b in j:
            ends=[grow(m,{m.berth(k)},2) for k in (a,b)]
            nav=lambda p:inside(*p,(1650,332,1786,426)) and m.s.ppd[p[1],p[0]] in NAV[:2]
            show=lambda p:nav(p) and visible[p[1],p[0]]
            rec={kind:len(r)-1 if r else None
                 for kind,ok in (('ppd',nav),('visible',show)) for r in [path(*ends,m.edges,ok)]}
            rows.append(dict(version=version,a=a,b=b,berth_a=m.berth(a),berth_b=m.berth(b),**rec))
            print('PACKED_BERTH', version,a,b,rec['ppd'],rec['visible'])
    write_csv(EVID/'fleet_named_packed_berths.csv',rows)

def main():
    maps={tag:Map(tag) for tag in ('L','T_u','V3')}
    records={}
    for tag,m in maps.items():
        roads,_=road(m)
        channel=local_channel(m)
        nodes=hlp_nodes(m)
        ids=[m.s.keys.index(k) for k in (*JK,'att_sea_changjiang')]
        details={i:n for i,n in nodes.items() if n['region'] in ids}
        records[tag]=dict(roads=roads, channel=channel, hlp=details, road_table_sha=m.road_sha)
    dump(EVID/'routes.json',records)
    packed_named_routes(maps)
    return fleet(maps['V3'], maps['T_u'])

if __name__ == '__main__':
    sys.exit(main())
