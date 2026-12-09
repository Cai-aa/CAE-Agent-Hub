"""Exact OCC fluid geometry and reproducible swept HEX meshes, all dimensions in m.

The Fluent ASCII face convention is inward toward c0 (Ansys Mesh File Format B.3).
No solver results are synthesized by this script.
"""
from pathlib import Path
import json
import math
import hashlib
import argparse
import numpy as np
import gmsh
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection

parser=argparse.ArgumentParser(description='Build exact SI 90-degree elbow geometry and two swept HEX meshes; no solver is invoked.')
parser.add_argument('--workdir',required=True,type=Path,help='Existing new run directory containing a confirmed job_spec.json')
args=parser.parse_args()
ROOT=args.workdir.resolve()
SPEC=json.loads((ROOT/'job_spec.json').read_text(encoding='utf-8-sig'))
g=SPEC['geometry']
if g.get('bend_angle_deg')!=90 or any(g[k]<=0 for k in ['diameter_m','bend_radius_m','inlet_length_m','outlet_length_m']):
    parser.error('Only a 90-degree elbow with positive dimensions is supported')
if g['bend_radius_m']<=g['diameter_m']/2:parser.error('Bend radius must exceed tube radius')
if SPEC.get('units')!='SI: m, kg, s, Pa':parser.error('job_spec units must explicitly be SI: m, kg, s, Pa')
for level in ['coarse','fine']:
    if any(type(SPEC['meshes'][level][k]) is not int or SPEC['meshes'][level][k]<1 for k in ['side','radial','inlet_layers','bend_layers','outlet_layers']):parser.error('Mesh counts must be positive integers')
if not 0<SPEC['meshes']['square_ratio']<1/2**.5:parser.error('square_ratio must be within (0,1/sqrt(2))')
if any((ROOT/p).exists() for p in ['elbow90_fluid_SI.step','elbow90_fluid_SI.brep','coarse','fine']):
    parser.error('Refusing to overwrite existing geometry/mesh; choose a new run directory')
G = SPEC['geometry']
R, RC, LI, LO = G['diameter_m']/2, G['bend_radius_m'], G['inlet_length_m'], G['outlet_length_m']


def cad():
    gmsh.initialize()
    gmsh.option.setNumber('General.Terminal', 0)
    gmsh.model.add('elbow90_water_fluid_SI')
    occ = gmsh.model.occ
    inlet = occ.addCylinder(-LI, 0, 0, LI, 0, 0, R)
    bend = occ.addTorus(0, RC, 0, RC, R, angle=math.pi/2)
    occ.rotate([(3,bend)], 0,RC,0, 0,0,1, -math.pi/2)
    outlet = occ.addCylinder(RC,RC,0, 0,LO,0, R)
    volumes, _ = occ.fuse([(3,inlet)], [(3,bend),(3,outlet)])
    occ.synchronize()
    assert len(volumes)==1, volumes
    vol=occ.getMass(*volumes[0])
    expected=math.pi*R*R*(LI+LO+math.pi*RC/2)
    assert abs(vol/expected-1)<1e-8
    gmsh.model.addPhysicalGroup(3,[volumes[0][1]],name='water-fluid')
    groups={'inlet':[],'outlet':[],'walls':[]}
    for d,t in gmsh.model.getBoundary(volumes,oriented=False):
        c=occ.getCenterOfMass(d,t)
        area=occ.getMass(d,t)
        if abs(c[0]+LI)<1e-8 and abs(area-math.pi*R*R)<1e-8: groups['inlet'].append(t)
        elif abs(c[1]-(RC+LO))<1e-8 and abs(area-math.pi*R*R)<1e-8: groups['outlet'].append(t)
        else: groups['walls'].append(t)
    for name,tags in groups.items(): gmsh.model.addPhysicalGroup(2,tags,name=name)
    step_path=ROOT/'elbow90_fluid_SI.step'
    gmsh.write(str(step_path))
    # OCC exports numeric coordinates unchanged but defaults to millimetre metadata.
    # Our model coordinates are metres: correct the unit declaration, not the coordinates.
    step_text=step_path.read_text(encoding='ascii')
    if 'SI_UNIT(.MILLI.,.METRE.)' in step_text:
        assert step_text.count('SI_UNIT(.MILLI.,.METRE.)')==1
        step_text=step_text.replace('SI_UNIT(.MILLI.,.METRE.)','SI_UNIT($,.METRE.)')
    assert 'SI_UNIT($,.METRE.)' in step_text,'Unrecognized STEP unit metadata; inspect before proceeding'
    step_path.write_text(step_text,encoding='ascii')
    gmsh.write(str(ROOT/'elbow90_fluid_SI.brep'))
    bbox=gmsh.model.getBoundingBox(-1,-1)
    gmsh.finalize()
    gmsh.initialize()
    gmsh.option.setNumber('General.Terminal',0)
    gmsh.option.setString('Geometry.OCCTargetUnit','M')
    imported=gmsh.model.occ.importShapes(str(step_path))
    gmsh.model.occ.synchronize()
    reimport_volume=sum(gmsh.model.occ.getMass(d,t) for d,t in imported if d==3)
    gmsh.finalize()
    assert abs(reimport_volume/expected-1)<1e-8
    return {'kernel':'Gmsh/OpenCASCADE','units':'m','step_length_unit':'metre','step_reimport_target_unit':'M','step_reimport_volume_m3':reimport_volume,'volumes':1,'volume_m3':vol,'analytic_volume_m3':expected,'conservative_OCC_bounding_box_m':bbox,'analytic_bounding_box_m':[[-LI,-R,-R],[RC+R,RC+LO,R]],'surface_groups':groups}


def cross_section(ns,nr):
    a=R*SPEC['meshes']['square_ratio']
    points=[]; lookup={}; quads=[]
    def add(u,v):
        key=(round(float(u),13),round(float(v),13))
        if key not in lookup: lookup[key]=len(points);points.append((u,v))
        return lookup[key]
    center=np.empty((ns+1,ns+1),dtype=int)
    for j in range(ns+1):
        for i in range(ns+1): center[j,i]=add(-a+2*a*i/ns,-a+2*a*j/ns)
    for j in range(ns):
        for i in range(ns): quads.append([center[j,i],center[j,i+1],center[j+1,i+1],center[j+1,i]])
    for sector in range(4):
        ids=np.empty((nr+1,ns+1),dtype=int)
        for j in range(nr+1):
            v=j/nr
            for i in range(ns+1):
                u=i/ns
                if sector==0: sx,sy,deg=-a+2*a*u,-a,-135+90*u
                elif sector==1: sx,sy,deg=a,-a+2*a*u,-45+90*u
                elif sector==2: sx,sy,deg=a-2*a*u,a,45+90*u
                else: sx,sy,deg=-a,a-2*a*u,135+90*u
                ang=math.radians(deg)
                ids[j,i]=add((1-v)*sx+v*R*math.cos(ang),(1-v)*sy+v*R*math.sin(ang))
        for j in range(nr):
            for i in range(ns): quads.append([ids[j,i],ids[j+1,i],ids[j+1,i+1],ids[j,i+1]])
    xy=np.array(points);q=np.array(quads,dtype=np.int64)
    pp=xy[q]
    areas=.5*np.sum(pp[:,:,0]*np.roll(pp[:,:,1],-1,axis=1)-pp[:,:,1]*np.roll(pp[:,:,0],-1,axis=1),axis=1)
    assert np.all(areas>0)
    assert len(q)==ns*ns+4*ns*nr
    return xy,q,areas


def stations(cfg):
    ni,nb,no=cfg['inlet_layers'],cfg['bend_layers'],cfg['outlet_layers']
    cs=[];norm=[];ss=[]
    for x in np.linspace(-LI,0,ni+1): cs.append((x,0,0));norm.append((0,1,0));ss.append(x+LI)
    for theta in np.linspace(0,math.pi/2,nb+1)[1:]:
        cs.append((RC*math.sin(theta),RC*(1-math.cos(theta)),0))
        norm.append((-math.sin(theta),math.cos(theta),0));ss.append(LI+RC*theta)
    for y in np.linspace(0,LO,no+1)[1:]: cs.append((RC,RC+y,0));norm.append((-1,0,0));ss.append(LI+RC*math.pi/2+y)
    return np.array(cs),np.array(norm),np.array(ss)


def jacobians(points,hexes):
    # Standard HEX8 trilinear map: positive at all 2x2x2 Gauss points.
    signs=np.array([[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]])
    corners=points[hexes];vol=np.zeros(len(hexes));minimum=float('inf')
    for xi in [-1/math.sqrt(3),1/math.sqrt(3)]:
        for eta in [-1/math.sqrt(3),1/math.sqrt(3)]:
            for zeta in [-1/math.sqrt(3),1/math.sqrt(3)]:
                a=np.array([xi,eta,zeta]); deriv=np.empty((8,3))
                for j in range(3): deriv[:,j]=signs[:,j]*np.prod(1+signs[:,[k for k in range(3) if k!=j]]*a[[k for k in range(3) if k!=j]],axis=1)/8
                jac=np.einsum('nki,kj->nij',corners,deriv)
                det=np.linalg.det(jac);minimum=min(minimum,float(det.min()));vol+=det
    assert minimum>0, minimum
    return minimum,vol


def build(level,cfg):
    out=ROOT/level;out.mkdir(exist_ok=True)
    xy,q,areas=cross_section(cfg['side'],cfg['radial']);c,n,s=stations(cfg)
    xyz=c[:,None,:]+xy[None,:,0,None]*n[:,None,:]+xy[None,:,1,None]*np.array([0.,0.,1.])
    ncross=len(xy);nq=len(q);nlayers=len(c)-1
    xyz=xyz.reshape(-1,3)
    cells=np.concatenate([np.hstack((q+k*ncross,q+(k+1)*ncross)) for k in range(nlayers)])
    minjac,volumes=jacobians(xyz,cells)
    # Outward node order per standard HEX8 cell; reverse to point toward Fluent c0.
    localfaces=[[0,3,2,1],[4,5,6,7],[0,1,5,4],[1,2,6,5],[2,3,7,6],[3,0,4,7]]
    faces={}
    for ci,cell in enumerate(cells,1):
        for f in localfaces:
            verts=tuple(int(cell[j])+1 for j in f[::-1]);key=tuple(sorted(verts))
            if key in faces:
                item=faces[key]
                assert item[2]==0,'non-manifold face'
                item[2]=ci
            else: faces[key]=[verts,ci,0]
    zones={11:[],12:[],13:[],14:[],15:[],16:[],17:[],18:[]}
    ni,nb=cfg['inlet_layers'],cfg['bend_layers']
    for face in faces.values():
        ids=np.array(face[0])-1;stations_of_nodes=ids//ncross
        if face[2]:
            if np.all(stations_of_nodes==ni): zid=17
            elif np.all(stations_of_nodes==ni+nb): zid=18
            else:zid=16
        elif np.all(stations_of_nodes==0):zid=11
        elif np.all(stations_of_nodes==nlayers):zid=12
        else:
            layer=(face[1]-1)//nq
            zid=13 if layer<ni else 14 if layer<ni+nb else 15
        zones[zid].append(face)
    names={11:('velocity-inlet','inlet',10),12:('pressure-outlet','outlet',5),13:('wall','wall-inlet',3),14:('wall','wall-bend',3),15:('wall','wall-outlet',3),16:('interior','interior',2),17:('interior','bend-entry',2),18:('interior','bend-exit',2)}
    path=out/'elbow90.msh'
    with path.open('w',encoding='ascii',newline='\n') as f:
        f.write('(0 "90-degree elbow: coordinates in meters, structured conformal HEX8")\n(2 3)\n')
        f.write(f'(10 (0 1 {len(xyz):x} 0))\n(10 (1 1 {len(xyz):x} 1 3)(\n')
        np.savetxt(f,xyz,fmt='%.15e');f.write('))\n')
        f.write(f'(12 (0 1 {len(cells):x} 0))\n(12 (2 1 {len(cells):x} 1 4))\n')
        f.write(f'(13 (0 1 {len(faces):x} 0))\n')
        start=1
        for zid,ff in zones.items():
            ztype,name,bc=names[zid]
            f.write(f'(13 ({zid:x} {start:x} {start+len(ff)-1:x} {bc:x} 4)(\n')
            for verts,c0,c1 in ff:f.write(' '.join(f'{v:x}' for v in (*verts,c0,c1))+'\n')
            f.write('))\n');start+=len(ff)
        f.write('(39 (2 fluid water-fluid 1)())\n')
        for zid,(ztype,name,bc) in names.items():f.write(f'(39 ({zid} {ztype} {name} 1)())\n')
    # Boundary-only STL for independent fluid-volume viewing.
    with (out/'elbow90_boundary.stl').open('w',encoding='ascii') as f:
        f.write('solid elbow90\n')
        for zid in [11,12,13,14,15]:
            for verts,_,__ in zones[zid]:
                p=xyz[np.array(verts[::-1])-1]
                for tri in [p[[0,1,2]],p[[0,2,3]]]:
                    normal=np.cross(tri[1]-tri[0],tri[2]-tri[0]);normal/=np.linalg.norm(normal)
                    f.write('facet normal '+' '.join(map(str,normal))+'\n outer loop\n')
                    for vertex in tri:f.write('  vertex '+' '.join(map(str,vertex))+'\n')
                    f.write(' endloop\nendfacet\n')
        f.write('endsolid elbow90\n')
    np.savez_compressed(out/'mesh_arrays.npz',points=xyz,hexes=cells,cross_section=xy,cross_quads=q,centerline=c,arc_length=s,volumes=volumes)
    expected_area=math.pi*R*R
    info={'level':level,'units':'m','cross_section_quads':nq,'cells':len(cells),'nodes':len(xyz),'faces':len(faces),'hexahedron_percent':100.,'negative_or_zero_gauss_jacobians':0,'minimum_gauss_jacobian_m3':minjac,'volume_m3':float(volumes.sum()),'bounding_box_m':[xyz.min(0).tolist(),xyz.max(0).tolist()],'inlet_area_m2':float(areas.sum()),'analytic_inlet_area_m2':expected_area,'inlet_polygon_area_error_percent':100*(areas.sum()/expected_area-1),'boundary_faces':{names[zid][1]:len(ff) for zid,ff in zones.items()},'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'counts':cfg}
    (out/'mesh_manifest.json').write_text(json.dumps(info,indent=2),encoding='utf-8')
    segments=[]
    for quad in q:
        for i in range(4):segments.append(xy[[quad[i],quad[(i+1)%4]]]*1000)
    fig,axes=plt.subplots(1,2,figsize=(13,5),gridspec_kw={'width_ratios':[1,2]})
    axes[0].add_collection(LineCollection(segments,linewidths=.45,colors='#164b6e'));axes[0].set_xlim(-11,11);axes[0].set_ylim(-11,11);axes[0].set_aspect('equal');axes[0].set_xlabel('u [mm]');axes[0].set_ylabel('z [mm]');axes[0].set_title(f'{level}: cross-section O-grid')
    axes[1].plot(c[:,0]*1000,c[:,1]*1000,'k--',lw=.7)
    for sign in [-1,1]:axes[1].plot((c[:,0]+sign*R*n[:,0])*1000,(c[:,1]+sign*R*n[:,1])*1000,color='#164b6e')
    for k in range(len(c)):
        axes[1].plot((c[k,0]+np.array([-R,R])*n[k,0])*1000,(c[k,1]+np.array([-R,R])*n[k,1])*1000,color='#4998b3',lw=.25)
    axes[1].set_aspect('equal');axes[1].set_xlabel('x [mm]');axes[1].set_ylabel('y [mm]');axes[1].set_title(f'{len(cells):,} HEX cells; 90 deg bend, D=20 mm, Rc=60 mm')
    fig.tight_layout();fig.savefig(out/'geometry_mesh.png',dpi=180);plt.close(fig)
    print(json.dumps(info),flush=True)
    return info


if __name__=='__main__':
    geometry=cad();(ROOT/'geometry_validation.json').write_text(json.dumps(geometry,indent=2),encoding='utf-8')
    for level in ['coarse','fine']:
        build(level,SPEC['meshes'][level])
