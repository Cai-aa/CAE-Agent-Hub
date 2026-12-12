"""Read ONLY solver-exported results; create traceable metrics, figures and report."""
from pathlib import Path
import json, math, re, hashlib, argparse
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.tri as mtri

parser=argparse.ArgumentParser(description='Review actual Fluent steady laminar elbow outputs without modifying input files; no live solver connection is made.')
parser.add_argument('--workdir',required=True,type=Path)
parser.add_argument('--output-dir',required=True,type=Path)
parser.add_argument('--docx',action='store_true',help='Also write an editable Word summary; needs python-docx')
args=parser.parse_args()
if args.docx:
    try:import docx
    except ImportError:parser.error('--docx requires python-docx in this interpreter; choose an existing compatible runtime or omit --docx for Markdown. No output directory was created.')
ROOT=args.workdir.resolve();OUT=args.output_dir.resolve()
if ROOT==OUT or ROOT in OUT.parents:parser.error('Use a separate output directory outside the source run to preserve the input evidence')
if OUT.exists():parser.error('Output directory exists; use a new review directory')
SPEC=json.loads((ROOT/'job_spec.json').read_text(encoding='utf-8-sig'))
if SPEC['geometry'].get('bend_angle_deg')!=90:parser.error('This coordinate-based reviewer supports only 90-degree elbow geometry')
if any(SPEC['physics'][k]<=0 for k in ['density_kg_m3','viscosity_Pa_s','inlet_velocity_m_s']):parser.error('Positive density, viscosity and inlet velocity are required for this benchmark')
if SPEC['physics']['viscous_model']!='laminar' or SPEC['physics']['time']!='steady':parser.error('This parser is validated for steady laminar continuity and three momentum equations')
for level in ['coarse','fine']:
    for name in ['elbow90.msh','mesh_manifest.json','fluent.trn','integral-monitors.out','midplane.csv','walls.csv','ports.csv','volume_maximums.txt','volume_minimums.txt','wall_shear_integrals.txt']:
        if not (ROOT/level/name).is_file():parser.error('Missing actual solver input/output: '+str(ROOT/level/name))
OUT.mkdir(parents=True)

G=SPEC['geometry'];P=SPEC['physics']
D=G['diameter_m'];R=D/2;RC=G['bend_radius_m'];LI=G['inlet_length_m'];LO=G['outlet_length_m']
U=P['inlet_velocity_m_s'];RHO=P['density_kg_m3'];MU=P['viscosity_Pa_s']
FIG=OUT/'figures';FIG.mkdir(exist_ok=True)
plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'savefig.dpi':180})


def exported_csv(path):
    names=[s.strip() for s in path.read_text(encoding='utf-8').splitlines()[0].split(',')]
    a=np.loadtxt(path,delimiter=',',skiprows=1)
    return {name:a[:,i] for i,name in enumerate(names)}


def net_values(path):
    return [float(x) for x in re.findall(r'(?m)^\s*Net\s+([-+\d.eE]+)',path.read_text(encoding='utf-8'))]


def path_coordinates(x,y,z):
    s=np.empty_like(x);u=np.empty_like(x)
    inlet=x<0;outlet=(~inlet)&(y>RC);bend=~(inlet|outlet)
    s[inlet]=LI+x[inlet];u[inlet]=y[inlet]
    s[outlet]=LI+math.pi*RC/2+y[outlet]-RC;u[outlet]=RC-x[outlet]
    angle=np.arctan2(x[bend],RC-y[bend])
    s[bend]=LI+RC*angle;u[bend]=RC-np.hypot(x[bend],y[bend]-RC)
    return s,u,np.arctan2(z,u)


def read_level(level):
    p=ROOT/level
    lines=(p/'integral-monitors.out').read_text(encoding='utf-8').splitlines()
    columns=re.findall(r'"([^"]+)"',lines[2]);a=np.loadtxt(p/'integral-monitors.out',skiprows=3)
    mon={name:a[:,i] for i,name in enumerate(columns)}
    last={name:float(v[-1]) for name,v in mon.items()}
    last['iterations']=int(last.pop('Iteration'))
    last['full_pipe_static_drop_Pa']=last['p-inlet']-last['p-outlet']
    last['elbow_static_drop_Pa']=last['p-bend-entry']-last['p-bend-exit']
    last['total_pressure_loss_Pa']=last['pt-inlet']-last['pt-outlet']
    last['mass_imbalance_percent']=abs(last['mdot-inlet']+last['mdot-outlet'])/abs(last['mdot-inlet'])*100
    dp=mon['p-inlet']-mon['p-outlet']
    last['dp_last20_range_percent']=float(np.ptp(dp[-20:])/abs(dp[-1])*100)
    text=(p/'fluent.trn').read_text(encoding='utf-8',errors='replace')
    residuals=[]
    for line in text.splitlines():
        words=line.split()
        if len(words)>=6 and words[0].isdigit():
            try:values=[float(w) for w in words[1:5]]
            except ValueError:continue
            if ':' not in words[5]:continue
            residuals.append([int(words[0]),*values])
    residuals=np.array(residuals)
    assert len(residuals)>0 and int(residuals[-1,0])==last['iterations']
    last['final_scaled_residuals']=dict(zip(['continuity','x-velocity','y-velocity','z-velocity'],map(float,residuals[-1,1:])))
    last['native_convergence_message']=bool(re.search(r'!\s*'+str(last['iterations'])+r'\s+solution is converged',text))
    np.savetxt(OUT/(level+'_residual_history.csv'),residuals,delimiter=',',header='iteration,continuity,x-velocity,y-velocity,z-velocity',comments='')
    mesh=json.loads((p/'mesh_manifest.json').read_text(encoding='utf-8'))
    vmax=net_values(p/'volume_maximums.txt');vmin=net_values(p/'volume_minimums.txt');shear=net_values(p/'wall_shear_integrals.txt')
    assert len(vmax)==4 and len(vmin)==3 and len(shear)==4
    last['native_maximums']=dict(zip(['cell_equiangle_skew','aspect_ratio','velocity_magnitude_m_s','static_pressure_Pa'],vmax))
    last['native_minimums']=dict(zip(['orthogonal_quality','cell_volume_m3','static_pressure_Pa'],vmin))
    last['wall_shear_force_N']=dict(zip(['x','y','z','integral_magnitude'],shear))
    last['wall_shear_resultant_N']=float(np.linalg.norm(shear[:3]))
    last['mesh']=mesh
    last['expected_discrete_mass_flow_kg_s']=RHO*U*mesh['inlet_area_m2']
    last['expected_CAD_mass_flow_kg_s']=RHO*U*math.pi*R*R
    plane=exported_csv(p/'midplane.csv');walls=exported_csv(p/'walls.csv');ports=exported_csv(p/'ports.csv')
    s,u,phi=path_coordinates(plane['x-coordinate'],plane['y-coordinate'],plane['z-coordinate'])
    plane.update(s=s,u=u,phi=phi)
    sw,uw,pw=path_coordinates(walls['x-coordinate'],walls['y-coordinate'],walls['z-coordinate'])
    walls.update(s=sw,u=uw,phi=pw)
    outlet=np.abs(ports['y-coordinate']-(RC+LO))<1e-6
    last['outlet_minimum_y_velocity_m_s']=float(ports['y-velocity'][outlet].min())
    last['outlet_reverse_flow_facets']=int(np.sum(ports['y-velocity'][outlet]<-1e-9))
    near45=np.abs(s-(LI+math.pi*RC/4))<math.pi*RC/(2*SPEC['meshes'][level]['bend_layers'])
    po=plane['pressure'][near45&(u<-.6*R)];pi=plane['pressure'][near45&(u>.6*R)]
    last['bend45_outer_minus_inner_pressure_Pa']=float(po.mean()-pi.mean())
    candidates=np.where(near45)[0]
    maximum=candidates[np.argmax(plane['velocity-magnitude'][near45])]
    last['bend45_peak_velocity_u_over_R']=float(u[maximum]/R)
    last['outlet_umax_over_bulk']=last['umax-outlet']/U
    checks={
      'native_converged':last['native_convergence_message'],
      'residuals_pass':max(last['final_scaled_residuals'].values())<SPEC['acceptance']['scaled_residual_target'],
      'mass_conservation_pass':last['mass_imbalance_percent']<SPEC['acceptance']['mass_imbalance_percent'],
      'pressure_drop_stability_pass':last['dp_last20_range_percent']<SPEC['acceptance']['dp_monitor_change_percent'],
      'positive_cell_volume':vmin[1]>0,
      'orthogonal_quality_pass':vmin[0]>SPEC['acceptance']['min_orthogonal_quality'],
      'equiangle_skew_pass':vmax[0]<SPEC['acceptance']['max_skewness'],
      'no_sampled_outlet_backflow':last['outlet_reverse_flow_facets']==0,
      'positive_static_and_total_pressure_losses':last['full_pipe_static_drop_Pa']>0 and last['total_pressure_loss_Pa']>0,
      'outer_bend_pressure_above_inner':last['bend45_outer_minus_inner_pressure_Pa']>0,
      'bend_velocity_peak_shifted_toward_outer_wall':last['bend45_peak_velocity_u_over_R']<0,
      'inlet_mass_flow_matches_discrete_area':abs(last['mdot-inlet']/last['expected_discrete_mass_flow_kg_s']-1)<1e-6
    }
    last['checks']=checks
    (OUT/(level+'_results.json')).write_text(json.dumps(last,ensure_ascii=False,indent=2),encoding='utf-8')
    return last,mon,residuals,plane,walls,ports


def inside(x,y):
    return ((x<0)&(x>=-LI-1e-6)&(abs(y)<=R+1e-6))|((y>RC)&(y<=RC+LO+1e-6)&(abs(x-RC)<=R+1e-6))|((x>=0)&(y<=RC)&(abs(np.hypot(x,y-RC)-RC)<=R+1e-6))


def contour_fig(fine):
    p=fine[3];x=p['x-coordinate'];y=p['y-coordinate']
    tri=mtri.Triangulation(x,y);t=tri.triangles
    cx=x[t].mean(1);cy=y[t].mean(1)
    edges=np.maximum.reduce([np.hypot(x[t[:,i]]-x[t[:,(i+1)%3]],y[t[:,i]]-y[t[:,(i+1)%3]]) for i in range(3)])
    tri.set_mask((~inside(cx,cy))|(edges>1.5*R))
    fig,axes=plt.subplots(2,2,figsize=(12,9),gridspec_kw={'width_ratios':[1.8,1]})
    for row,(field,label,cmap) in enumerate([('velocity-magnitude','Velocity magnitude [m/s]','viridis'),('pressure','Static gauge pressure [Pa]','turbo')]):
        values=p[field];levels=np.linspace(values.min(),values.max(),36)
        for col in [0,1]:
            ax=axes[row,col];cn=ax.tricontourf(tri,values,levels=levels,cmap=cmap)
            ax.set_aspect('equal');ax.set_xlabel('x [m]');ax.set_ylabel('y [m]')
            ax.set_title(label+(' - full midplane' if col==0 else ' - elbow detail'))
            if col==1:ax.set_xlim(-2.5*R,RC+2.5*R);ax.set_ylim(-2.5*R,RC+2.5*R)
            fig.colorbar(cn,ax=ax,fraction=.045,pad=.03)
    near=(x>-R)&(y<RC+2*R);inds=np.where(near)[0][::15]
    axes[0,1].quiver(x[inds],y[inds],p['x-velocity'][inds],p['y-velocity'][inds],color='white',scale=.7,width=.003)
    fig.suptitle('Fine mesh: native Fluent-exported midplane fields (local interpolation)',fontsize=12)
    fig.tight_layout();fig.savefig(FIG/'velocity_pressure.png');plt.close(fig)


def wall_fig(fine):
    w=fine[4];tau=w['wall-shear'];fig,axes=plt.subplots(1,2,figsize=(13,4.5))
    sc=axes[0].scatter(w['s']/D,np.degrees(w['phi']),c=tau,s=3,cmap='inferno',rasterized=True)
    axes[0].set_xlabel('Centerline distance / D');axes[0].set_ylabel('Cross-section angle [deg]');axes[0].set_title('Wall shear stress [Pa], all walls')
    for a in [LI/D,(LI+math.pi*RC/2)/D]:axes[0].axvline(a,color='cyan',lw=.8,ls='--')
    fig.colorbar(sc,ax=axes[0],label='Pa')
    bend=(w['s']>=LI)&(w['s']<=LI+math.pi*RC/2)
    theta=(w['s'][bend]-LI)/RC*180/math.pi
    sc=axes[1].scatter(theta,np.degrees(w['phi'][bend]),c=tau[bend],s=7,cmap='inferno',rasterized=True)
    axes[1].set_xlabel('Bend angle [deg]');axes[1].set_ylabel('Cross-section angle [deg]');axes[1].set_title('Elbow wall shear detail (phi=180 deg: outer wall)')
    fig.colorbar(sc,ax=axes[1],label='Pa');fig.tight_layout();fig.savefig(FIG/'wall_shear.png');plt.close(fig)


def compare_fig(data):
    fig,axes=plt.subplots(2,2,figsize=(12,8))
    colors=['#186c9c','#d27b18']
    for color,(level,items) in zip(colors,data.items()):
        r,m,res,*_=items
        axes[0,0].semilogy(res[:,0],res[:,1],label=level+' continuity',color=color)
        axes[0,0].semilogy(res[:,0],np.max(res[:,2:],axis=1),label=level+' max momentum',color=color,ls='--')
        axes[0,1].plot(m['Iteration'],m['p-inlet']-m['p-outlet'],label=level,color=color)
        imbalance=100*abs(m['mdot-inlet']+m['mdot-outlet'])/abs(m['mdot-inlet'])
        axes[1,0].semilogy(m['Iteration'],np.maximum(imbalance,1e-14),label=level,color=color)
        dp=m['p-inlet']-m['p-outlet'];axes[1,1].plot(m['Iteration'][-30:],(dp[-30:]/dp[-1]-1)*100,label=level,color=color)
    axes[0,0].axhline(SPEC['acceptance']['scaled_residual_target'],color='gray',ls=':');axes[0,0].set_ylabel('Scaled residual')
    axes[0,1].set_ylabel('Full-pipe static pressure drop [Pa]')
    axes[1,0].axhline(SPEC['acceptance']['mass_imbalance_percent'],color='gray',ls=':');axes[1,0].set_ylabel('Normalized mass imbalance [%]')
    axes[1,1].set_ylabel('Last 30 iteration dp deviation [%]')
    for ax in axes.flat:ax.set_xlabel('Iteration');ax.legend(fontsize=8);ax.grid(alpha=.2)
    fig.tight_layout();fig.savefig(FIG/'convergence.png');plt.close(fig)


def profile_fig(data):
    fig,axes=plt.subplots(1,2,figsize=(11,4.5))
    for level,items in data.items():
        p=items[3];x=p['x-coordinate'];y=p['y-coordinate'];u=p['u'];vel=p['velocity-magnitude']
        for ax,axis,target,region in [(axes[0],x,-min(LI/6,5*D),x<0),(axes[1],y,RC+LO-min(.5*D,LO/4),y>RC)]:
            positions=np.unique(axis[region]);selected=positions[np.argmin(abs(positions-target))]
            mask=region&(abs(axis-selected)<1e-7)
            order=np.argsort(u[mask]);ax.plot(u[mask][order]/R,vel[mask][order]/U,'.-',label=level,ms=3)
    uv=np.linspace(-1,1,200)
    for ax in axes:
        ax.plot(uv,2*(1-uv*uv),'k--',label='Fully developed straight-pipe reference')
        ax.set_xlabel('Local transverse coordinate / R');ax.set_ylabel('Speed / inlet bulk speed');ax.grid(alpha=.2);ax.legend(fontsize=8)
    axes[0].set_title('Upstream straight-leg profile')
    axes[1].set_title('Downstream straight-leg profile')
    fig.tight_layout();fig.savefig(FIG/'velocity_profiles.png');plt.close(fig)



def saved_solution_integrity():
    mpath=ROOT/'file_manifest.json'
    baseline={str(k).replace('\\','/'):v for k,v in json.loads(mpath.read_text(encoding='utf-8-sig')).items()} if mpath.is_file() else {}
    rows=[];mismatches=[];missing_pairs=[]
    for level in ['coarse','fine']:
        files=sorted(list((ROOT/level).glob('*.cas.h5'))+list((ROOT/level).glob('*.dat.h5')))
        for path in files:
            relative=path.relative_to(ROOT).as_posix();actual=hashlib.sha256(path.read_bytes()).hexdigest()
            expected=baseline.get(relative,{}).get('sha256')
            pair=path.with_name(path.name.replace('.cas.h5','.dat.h5') if path.name.endswith('.cas.h5') else path.name.replace('.dat.h5','.cas.h5'))
            if not pair.is_file():missing_pairs.append(relative)
            if expected and actual!=expected:mismatches.append(relative)
            rows.append({'file':relative,'current_sha256':actual,'manifest_sha256':expected,'match':actual==expected if expected else None})
    status='mismatch_or_missing_pair' if mismatches or missing_pairs else ('hashes_match_manifest' if rows and all(r['match'] is True for r in rows) else 'not_fully_verified')
    return {'status':status,'manifest_present':mpath.is_file(),'files':rows,'mismatches':mismatches,'missing_pairs':missing_pairs,'scope':'File integrity only; matching hashes do not establish physical validation or current GUI state'}

def word_report(md,path):
    from docx import Document
    from docx.shared import Cm,Pt
    from docx.oxml.ns import qn
    d=Document();sec=d.sections[0]
    sec.page_width=Cm(21);sec.page_height=Cm(29.7)
    sec.left_margin=sec.right_margin=Cm(1.8);sec.top_margin=sec.bottom_margin=Cm(1.8)
    for name in ['Normal','Caption','Title','Heading 1']:
        st=d.styles[name];st.font.name='Times New Roman';st.font.size=Pt(10.5 if name in ['Normal','Caption'] else 15)
        st.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'宋体' if name in ['Normal','Caption'] else '黑体')
    lines=md.splitlines();i=0
    while i<len(lines):
        line=lines[i]
        if not line.strip():i+=1;continue
        if line.startswith('|'):
            block=[]
            while i<len(lines) and lines[i].startswith('|'):
                row=[v.strip() for v in lines[i].strip('|').split('|')]
                if not all(re.fullmatch('[-: ]+',v) for v in row):block.append(row)
                i+=1
            table=d.add_table(rows=0,cols=len(block[0]));table.style='Table Grid'
            for row in block:
                cells=table.add_row().cells
                for cell,value in zip(cells,row):cell.text=value
            continue
        if line.startswith('# '):d.add_paragraph(line[2:],style='Title')
        elif line.startswith('## '):d.add_heading(line[3:],level=1)
        elif line.startswith('!['):
            m=re.match(r'!\[([^]]*)\]\(([^)]+)\)',line)
            d.add_picture(str(OUT/m[2]),width=Cm(16.5));d.add_paragraph(m[1],style='Caption')
        else:d.add_paragraph(line.replace('**',''))
        i+=1
    d.save(path)

if __name__=='__main__':
    data={level:read_level(level) for level in ['coarse','fine']}
    for level,items in data.items():
        r=items[0]
        actual_hash=hashlib.sha256((ROOT/level/'elbow90.msh').read_bytes()).hexdigest()
        r['checks']['mesh_sha256_matches_manifest']=actual_hash==r['mesh']['sha256']
        log=(ROOT/level/'fluent.trn').read_text(encoding='utf-8',errors='replace')
        bad=[s for s in log.splitlines() if re.search(r'(?i)\b(error|fatal|divergen\w*|floating point exception)\b',s)]
        r['checks']['no_error_keywords_in_checked_solver_log']=not bad
        r['solver_log_error_keyword_lines']=bad
        (OUT/(level+'_results.json')).write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
    contour_fig(data['fine']);wall_fig(data['fine']);compare_fig(data);profile_fig(data)
    c=data['coarse'][0];f=data['fine'][0]
    labels={'full_pipe_static_drop_Pa':('全管静压降','Pa'),'elbow_static_drop_Pa':('弯管截面静压差','Pa'),'total_pressure_loss_Pa':('全管总压损失','Pa'),'mdot-inlet':('入口质量流量','kg/s'),'mdot-outlet':('出口质量流量','kg/s'),'u-outlet':('出口平均速度模','m/s'),'umax-outlet':('出口最大速度模','m/s'),'tau-bend-mean':('弯管平均剪切应力','Pa'),'tau-bend-max':('弯管最大剪切应力','Pa')}
    comparison={k:{'coarse':c[k],'fine':f[k],'absolute_change_percent_of_fine':abs(c[k]-f[k])/abs(f[k])*100 if f[k] else None} for k in labels}
    passed=all(all(items[0]['checks'].values()) for items in data.values())
    integrity=saved_solution_integrity()
    automatic_passed=passed and not integrity['mismatches'] and not integrity['missing_pairs']
    summary={'automatic_checks_passed':automatic_passed,'case_data_integrity':integrity,'numeric_checks_passed':passed,'checks':{level:items[0]['checks'] for level,items in data.items()},'comparison':comparison,'source_run':str(ROOT),'live_solver_status':'Not queried by this offline script; agent must separately record actual MCP readback','full_momentum_balance':'Not established by these automatic checks; audit all pressure/viscous/port traction/momentum terms separately','thermal_balance':'Not established; inspect energy model and actual thermal flux coverage','mechanical_energy_balance':'Not established by positive total-pressure loss alone','mesh_independence':'Two-level sensitivity only; no observed order/asymptotic verification','external_physics_validation':'Not performed by this script'}
    (OUT/'validation.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    table='| 结果量 | 粗网格 | 细网格 | 相对细网格差异 |\n|---|---:|---:|---:|\n'
    for key,(label,unit) in labels.items():
        change=comparison[key]['absolute_change_percent_of_fine'];change_text=f'{change:.3f}%' if change is not None else '未定义（细网格值为零）'
        table+=f'| {label} [{unit}] | {c[key]:.8g} | {f[key]:.8g} | {change_text} |\n'
    quality='| 指标 | 粗网格 | 细网格 |\n|---|---:|---:|\n'
    for label,cv,fv in [('单元数',c['mesh']['cells'],f['mesh']['cells']),('最小正交质量',c['native_minimums']['orthogonal_quality'],f['native_minimums']['orthogonal_quality']),('最大偏斜率',c['native_maximums']['cell_equiangle_skew'],f['native_maximums']['cell_equiangle_skew']),('迭代次数',c['iterations'],f['iterations']),('质量不平衡 [%]',c['mass_imbalance_percent'],f['mass_imbalance_percent']),('末20步压降波动 [%]',c['dp_last20_range_percent'],f['dp_last20_range_percent'])]:quality+=f'| {label} | {cv:.8g} | {fv:.8g} |\n'
    failed={level:[k for k,v in items[0]['checks'].items() if not v] for level,items in data.items()}
    md=f'''# 90°弯管水流仿真复核总结

来源目录：{ROOT}

## 模型与自动复核结论

D={D:g} m，Rc={RC:g} m，入口/出口直段={LI:g}/{LO:g} m；ρ={RHO:g} kg/m³，μ={MU:g} Pa·s，U={U:g} m/s，Re={RHO*U*D/MU:.6g}。黏性模型与全部求解条件以job_spec及另存的真实MCP设置回读为准。

保存解文件一致性：{integrity['status']}。与输入目录原清单不符：{integrity['mismatches']}；缺少配对文件：{integrity['missing_pairs']}。未提供清单或解文件时不证明版本一致；存在差异时保留报告并返回失败，不重写原清单，也不自动判定物理结果错误。

本次离线数值检查：{'通过' if passed else '存在未通过项'}。未通过项：{json.dumps(failed,ensure_ascii=False)}。该结果只对应列出的数值/网格/趋势检查，不能扩展为当前会话、完整动量/能量闭合或工程适用性已验证。

{quality}

质量不平衡=|ṁin+ṁout|/|ṁin|×100%，采用原生报告符号与质量通量。按job_spec的acceptance阈值判断残差、质量、压降稳定性和质量指标；数据缺失会报错，不填造结果。

## 提取结果与两级网格敏感性

{table}

全管静压降、弯管两端静压差和质量加权总压损失采用不同截面/定义。弯管端面静压差含曲率压力再分布，不直接称为充分恢复后的不可逆局部损失。圆周多边形几何离散造成的截面积差异与单次计算质量守恒分别检查。

两级差异不是实际误差上限；尚未获取实测收敛阶或验证渐近性。局部峰值变化需与位置、面积平均/高分位指标一同分析。

## 力、动量与能量的覆盖边界

细网格切向剪切场面积积分向量为({f['wall_shear_force_N']['x']:.8g}, {f['wall_shear_force_N']['y']:.8g}, {f['wall_shear_force_N']['z']:.8g}) N，合力模={f['wall_shear_resultant_N']:.8g} N。这不等于已测得压力+黏性总力，也不构成完整动量平衡证明。需由真实MCP补取原生力、进出口原生质量通量/质量加权速度、开口黏性牵引及体积源，并明确全部符号和归一化后再作结论。

本脚本不核验实时软件状态和Reference Values；需独立确认是否仍为空气默认参考量。若能量方程关闭，不称为热平衡已验证；正总压损失也不能替代体积黏性耗散与开口功项的机械能闭合。

## 场分布

云图来自实际Fluent导出的CSV并经本地插值；没有按理论值填造。原生图片显示异常不改变求解结果，异常须单独说明。

![收敛与守恒](figures/convergence.png)

![速度与静压](figures/velocity_pressure.png)

![壁面剪切](figures/wall_shear.png)

![速度剖面](figures/velocity_profiles.png)

## 下一步

1. 回读实际载入的case/data、材料/边界/模型与Reference Values，保存真实工具返回值；先处理未通过的数值检查。
2. 补全压力、黏性、开口牵引与动量通量收支；缺项时明确未建立完整闭合，不事后增加阈值宣布通过。
3. 需要实测收敛阶/渐近性时增设第三级网格；局部峰值与稳健统计量同时比较，预先确认误差目标。
4. 单独做出口长度敏感性、充分发展直管或匹配弯管基准验证；只有涉及温升/换热任务时另行定义热工况。
5. 最终报告由教师核对课程符合性、由负责工程师复核工程适用性；保存原始日志、成对case/data、积分、CSV和脚本。
'''
    (OUT/'SUMMARY.md').write_text(md,encoding='utf-8')
    if args.docx:word_report(md,OUT/'SUMMARY.docx')
    print(json.dumps({'automatic_checks_passed':automatic_passed,'case_data_integrity_status':integrity['status'],'numeric_checks_passed':passed,'failed_checks':failed,'summary':str(OUT/'SUMMARY.md'),'full_momentum_balance':'not established by this script'},ensure_ascii=False,indent=2))
    raise SystemExit(0 if automatic_passed else 2)
