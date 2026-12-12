"""Print version-grounded PyFluent Settings snippets; never starts Fluent itself."""
import argparse,json,math
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--workdir',required=True,type=Path)
p.add_argument('--level',required=True,choices=['coarse','fine'])
p.add_argument('--phase',required=True,choices=['import','configure','initialize','iterate','export','inspect'])
p.add_argument('--iterations',type=int,default=250)
a=p.parse_args();root=a.workdir.resolve();spec=json.loads((root/'job_spec.json').read_text(encoding='utf-8-sig'));physics=spec['physics'];g=spec['geometry'];dest=root/a.level
if physics['viscous_model']!='laminar' or physics['time']!='steady' or physics['energy'] or physics['gravity']:p.error('This recipe is validated for steady laminar isothermal flow without gravity; adapt the model and audit before using another regime')
if physics.get('wall')!='stationary no-slip':p.error('Moving/slip walls need an adapted recipe')
if any(physics[k]<=0 for k in ['density_kg_m3','viscosity_Pa_s','inlet_velocity_m_s']):p.error('Density, viscosity and inlet velocity must be positive')
if g.get('bend_angle_deg')!=90:p.error('This recipe uses the canonical 90-degree elbow zones')
if a.iterations<1:p.error('--iterations must be positive')
if not (dest/'elbow90.msh').is_file():p.error('Generate or verify the mesh before emitting solver code')
def path(name):return (dest/name).as_posix()
lines=[]
def emit(s):lines.append(s)
reports=[('p-inlet','surface-areaavg','pressure','inlet'),('p-outlet','surface-areaavg','pressure','outlet'),('p-bend-entry','surface-areaavg','pressure','bend-entry'),('p-bend-exit','surface-areaavg','pressure','bend-exit'),('mdot-inlet','surface-massflowrate',None,'inlet'),('mdot-outlet','surface-massflowrate',None,'outlet'),('u-outlet','surface-areaavg','velocity-magnitude','outlet'),('umax-outlet','surface-facetmax','velocity-magnitude','outlet'),('tau-bend-mean','surface-areaavg','wall-shear','wall-bend'),('tau-bend-max','surface-facetmax','wall-shear','wall-bend'),('pt-inlet','surface-massavg','total-pressure','inlet'),('pt-outlet','surface-massavg','total-pressure','outlet')]
names=[r[0] for r in reports]
if a.phase=='import':
    emit(f'solver.settings.file.read_mesh(file_name={path("elbow90.msh")!r})')
    emit(f'solver.transcript.start(file_name={path("fluent.trn")!r},write_to_stdout=True)')
    emit('solver.settings.mesh.check()');emit('solver.settings.mesh.quality()')
    emit("print({'fluid':solver.settings.setup.cell_zone_conditions.fluid.get_state(),'inlets':solver.settings.setup.boundary_conditions.velocity_inlet.get_object_names(),'outlets':solver.settings.setup.boundary_conditions.pressure_outlet.get_object_names(),'walls':solver.settings.setup.boundary_conditions.wall.get_object_names()})")
elif a.phase=='configure':
    for target,value in [('setup.general.solver.type','pressure-based'),('setup.general.solver.time','steady'),('setup.general.operating_conditions.gravity.enable',False),('setup.general.operating_conditions.operating_pressure',physics['operating_pressure_Pa']),('setup.models.viscous.model','laminar'),('setup.models.energy.enabled',False)]:emit(f'solver.settings.{target}={value!r}')
    emit("if 'water-constant' not in solver.settings.setup.materials.fluid.get_object_names():\n    solver.settings.setup.materials.fluid.create(name='water-constant')")
    emit(f"solver.settings.setup.materials.fluid['water-constant'].density.value={physics['density_kg_m3']!r}")
    emit(f"solver.settings.setup.materials.fluid['water-constant'].viscosity.value={physics['viscosity_Pa_s']!r}")
    emit("solver.settings.setup.cell_zone_conditions.fluid['water-fluid'].general.material='water-constant'")
    emit(f"solver.settings.setup.boundary_conditions.velocity_inlet['inlet'].momentum.velocity_magnitude.value={physics['inlet_velocity_m_s']!r}")
    emit(f"solver.settings.setup.boundary_conditions.pressure_outlet['outlet'].momentum.gauge_pressure.value={physics['outlet_gauge_pressure_Pa']!r}")
    emit("for name in ['wall-inlet','wall-bend','wall-outlet']:\n    solver.settings.setup.boundary_conditions.wall[name].momentum.wall_motion='Stationary Wall'\n    solver.settings.setup.boundary_conditions.wall[name].momentum.shear_condition='No Slip'")
    for key,val in [('density',physics['density_kg_m3']),('velocity',physics['inlet_velocity_m_s']),('area',math.pi*g['diameter_m']**2/4),('length',g['diameter_m']),('viscosity',physics['viscosity_Pa_s']),('pressure',physics['outlet_gauge_pressure_Pa'])]:emit(f'solver.settings.setup.reference_values.{key}={val!r}')
    emit("solver.settings.solution.methods.p_v_coupling.flow_scheme='Coupled'")
    emit("solver.settings.solution.methods.spatial_discretization.discretization_scheme={'mom':'second-order-upwind','pressure':'second-order'}")
    emit(f"for name in ['continuity','x-velocity','y-velocity','z-velocity']:\n    solver.settings.solution.monitor.residual.equations[name].absolute_criteria={spec['acceptance']['scaled_residual_target']!r}")
    for name,typ,field,surface in reports:
        state={'report_type':typ,'surface_names':[surface]}
        if field:state['field']=field
        emit(f'if {name!r} not in solver.settings.solution.report_definitions.surface.get_object_names():\n    solver.settings.solution.report_definitions.surface.create(name={name!r})')
        emit(f'solver.settings.solution.report_definitions.surface[{name!r}].set_state({state!r})')
    emit("if 'integral-monitors' not in solver.settings.solution.monitor.report_files.get_object_names():\n    solver.settings.solution.monitor.report_files.create(name='integral-monitors')")
    emit(f"solver.settings.solution.monitor.report_files['integral-monitors'].set_state({{'file_name':{path('integral-monitors.out')!r},'report_defs':{names!r},'frequency':1,'print':False,'active':True}})")
    emit("__return__={'models':solver.settings.setup.models.viscous.get_state(),'water':solver.settings.setup.materials.fluid['water-constant'].get_state(),'inlet':solver.settings.setup.boundary_conditions.velocity_inlet.get_state(),'outlet':solver.settings.setup.boundary_conditions.pressure_outlet.get_state(),'walls':solver.settings.setup.boundary_conditions.wall.get_state(),'reference_values':solver.settings.setup.reference_values.get_state(),'methods':solver.settings.solution.methods.get_state(),'criteria':solver.settings.solution.monitor.residual.equations.get_state()}")
    emit('print(__return__)')
elif a.phase=='initialize':
    if (dest/'initialized.cas.h5').exists():p.error('Refusing to replace initialized case/data; use a new run or explicitly adapt the emitted code after preserving originals')
    emit('solver.settings.solution.initialization.hybrid_initialize()')
    emit(f'solver.settings.file.write_case_data(file_name={path("initialized.cas.h5")!r})')
elif a.phase=='iterate':
    if (dest/'solved.cas.h5').exists():p.error('Refusing to replace saved solution; choose a distinct run')
    emit(f'solver.settings.solution.run_calculation.iterate(iter_count={a.iterations})')
    emit(f'solver.settings.file.write_case_data(file_name={path("solved.cas.h5")!r})')
    emit(f'__return__=solver.settings.solution.report_definitions.compute(report_defs={names!r})');emit('print(__return__)')
elif a.phase=='export':
    if any((dest/n).exists() for n in ['midplane.csv','walls.csv','ports.csv','volume_maximums.txt','volume_minimums.txt','wall_shear_integrals.txt','final.cas.h5']):p.error('Export targets exist; preserve them and use fresh file names')
    emit("if 'midplane-z0' not in solver.settings.results.surfaces.plane_surface.get_object_names():\n    solver.settings.results.surfaces.plane_surface.create(name='midplane-z0')")
    emit("solver.settings.results.surfaces.plane_surface['midplane-z0'].set_state({'method':'xy-plane','z':0.0})")
    for filename,surfaces,fields in [('midplane.csv',['midplane-z0'],['velocity-magnitude','pressure','x-velocity','y-velocity','z-velocity']),('walls.csv',['wall-inlet','wall-bend','wall-outlet'],['wall-shear','x-wall-shear','y-wall-shear','z-wall-shear','pressure']),('ports.csv',['inlet','outlet','bend-entry','bend-exit'],['pressure','velocity-magnitude','x-velocity','y-velocity','z-velocity'])]:emit(f"solver.settings.file.export.ascii(file_name={path(filename)!r},surface_name_list={surfaces!r},delimiter='comma',quantities={fields!r},location='cell-center')")
    for field in ['x-wall-shear','y-wall-shear','z-wall-shear','wall-shear']:emit(f"solver.settings.results.report.surface_integrals.integral(surface_names=['wall-inlet','wall-bend','wall-outlet'],report_of={field!r},write_to_file=True,file_name={path('wall_shear_integrals.txt')!r},append_data=True)")
    for operation,fields,filename in [('maximum',['cell-equiangle-skew','aspect-ratio','velocity-magnitude','pressure'],'volume_maximums.txt'),('minimum',['orthogonal-quality','cell-volume','pressure'],'volume_minimums.txt')]:
        for field in fields:emit(f"solver.settings.results.report.volume_integrals.{operation}(cell_zones=['water-fluid'],cell_function={field!r},write_to_file=True,file_name={path(filename)!r},append_data=True)")
    emit(f'solver.settings.file.write_case_data(file_name={path("final.cas.h5")!r})')
else:
    emit(f"__return__={{'version':str(solver.get_fluent_version()),'model':solver.settings.setup.models.viscous.get_state(),'reference_values':solver.settings.setup.reference_values.get_state(),'integrals':solver.settings.solution.report_definitions.compute(report_defs={names!r})}}")
    emit('print(__return__)')
print('\n'.join(lines))
