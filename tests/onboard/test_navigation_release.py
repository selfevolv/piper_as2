"""Release identity and packaging tests. SSH commands are never called."""
import copy
from onboard.navigation.stack import nav_launch
import hashlib
import importlib.util
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('deployment_navigation',Path(__file__).parents[2]/'scripts/deployment/deploy-navigation.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class ReleaseTests(unittest.TestCase):
    def test_lifecycle_release_refreshes_both_ends_of_private_protocols(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            old = root/'old'
            old.write_bytes(b'old')
            inputs = root/'inputs.json'
            pinned = ['cmu_live', 'libas2_scan.so', 'scan_planner_node', 'closed_loop_controller',
                      'planner.yaml', 'controllers.yaml', 'nav_scan.py', 'nav_drive.py',
                      'nav_boundary.py', 'navigation.py', 'nav_stack.py', 'verify-navigation.sh',
                      'libscan_planner_msgs__rosidl_typesupport_cpp.so',
                      'libscan_planner_msgs__rosidl_typesupport_introspection_cpp.so']
            inputs.write_text(json.dumps({name:str(old) for name in pinned}))
            with self.assertRaisesRegex(ValueError, 'rosidl_generator_c'):
                m.prepare(root, inputs, lifecycle=True)
            pinned.append('libscan_planner_msgs__rosidl_generator_c.so')
            inputs.write_text(json.dumps({name:str(old) for name in pinned}))
            release = m.prepare(root, inputs, lifecycle=True)
            self.assertNotEqual((release/'verify-navigation.sh').read_bytes(), b'old')
            for name in pinned:
                if name.endswith('.py') and name != 'nav_scan.py':
                    self.assertNotEqual((release/name).read_bytes(), b'old')
            self.assertEqual((release/'nav_scan.py').read_bytes(), b'old')
            self.assertTrue((release/'nav_scan_transport.py').is_file())
            self.assertEqual((release/'planner.yaml').read_bytes(), b'old')

    def test_prepare_is_reproducible_detects_tamper_and_keeps_source_exact(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);source=root/'baseline.py';source.write_bytes(b'# exact\r\n')
            names=m.DEFAULT_FILES+m.SHARED_FILES
            files={name:source for name in names}
            with patch.object(m,'sources',return_value=files):
                release=m.prepare(root/'out')
                self.assertEqual(m.prepare(root/'out'),release)
            self.assertEqual((release/'lio_registration.py').read_bytes(),source.read_bytes())
            (release/'lio_registration.py').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'digest'):m.verify(release)
    def test_checkout_layout_keeps_flat_release_and_legacy_standing_inputs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / 'cmu_live'
            binary.write_bytes(b'fixture')
            inputs = root / 'inputs.json'
            inputs.write_text(json.dumps({'cmu_live': str(binary),
                                          'nav_clock.py': str(m.ONBOARD / 'communication/nav_clock.py'),
                                          'nav_perception.py': str(m.ONBOARD / 'nav_perception.py')}))
            package = m.prepare(root, inputs)
            self.assertEqual(len(m.DEFAULT_FILES), len(set(m.DEFAULT_FILES)))
            for src in m.DEFAULT_SOURCES:
                if src != 'cmu_live':
                    self.assertEqual((package / Path(src).name).read_bytes(), (m.ONBOARD / src).read_bytes())
            for name in m.SHARED_FILES:
                self.assertEqual((package / name).read_bytes(), (m.SHARED_DIR / name).read_bytes())
            self.assertEqual((package / 'cmu_live').read_bytes(), binary.read_bytes())

    def test_missing_inputs_fail_without_network(self):
        with TemporaryDirectory() as folder:
            doc=Path(folder)/'inputs.json';doc.write_text(json.dumps({'navigation.py':str(Path(folder)/'missing.py')}))
            with self.assertRaisesRegex(ValueError,'Missing release'):m.sources(doc)
    def test_input_manifest_cannot_escape_release_directory(self):
        with TemporaryDirectory() as folder:
            doc=Path(folder)/'inputs.json';doc.write_text(json.dumps({'../escape':'somewhere'}))
            with self.assertRaisesRegex(ValueError,'filename'):m.sources(doc)
    def test_manifest_name_digest_identifies_all_payloads(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);bad=root/('nav-'+'a'*16)
            bad.mkdir();(bad/'SHA256SUMS').write_text('')
            with self.assertRaisesRegex(ValueError,'identity'):m.verify(bad)

    @unittest.skipUnless(os.name=='posix','Requires POSIX file/symlink semantics')
    def test_legacy_actual_unit_restores_on_rollback_and_failed_activation(self):
        for fail in (False,True):
            with self.subTest(failed_activation=fail),TemporaryDirectory() as folder:
                root=Path(folder);platform=root/'as2_platform';platform.mkdir()
                previous=platform/'nav-web-53c167401834';previous.mkdir()
                (previous/'as2-navigation.service').write_text('old archived unit')
                release=platform/('nav-'+'a'*16);release.mkdir()
                source=Path(__file__).parents[2]/'onboard/deployment/navigation/activate-navigation.sh'
                (release/'activate-navigation.sh').write_bytes(source.read_bytes())
                (release/'verify-navigation.sh').write_text('exit 0\n')
                (release/'as2-navigation.service').write_text('new unit')
                (release/'as2-lifecycle.service').write_text('supervisor')
                (platform/'navigation-current').symlink_to(previous.name)
                units=root/'.config/systemd/user';units.mkdir(parents=True)
                unit=units/'as2-navigation.service';unit.write_text('actual edited installed unit')
                tools=root/'bin';tools.mkdir()
                systemctl=tools/'systemctl'
                systemctl.write_text('#!/bin/bash\nif [[ $* == *"enable --now"* && ${FAIL_ACTIVATION:-0} == 1 ]]; then exit 1; fi\nexit 0\n')
                systemctl.chmod(0o755)
                env=dict(os.environ,HOME=str(root),PATH=str(tools)+os.pathsep+os.environ['PATH'],FAIL_ACTIVATION='1' if fail else '0')
                result=subprocess.run(['bash',str(release/'activate-navigation.sh')],env=env,capture_output=True,text=True)
                if fail:self.assertNotEqual(result.returncode,0)
                else:
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertEqual(os.readlink(platform/'navigation-current'),release.name)
                    result=subprocess.run(['bash',str(release/'activate-navigation.sh'),'--rollback'],env=env,capture_output=True,text=True)
                    self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(os.readlink(platform/'navigation-current'),previous.name)
                self.assertEqual(unit.read_text(),'actual edited installed unit')
                self.assertFalse(unit.is_symlink())
                self.assertFalse(os.path.lexists(units/'as2-lifecycle.service'))


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/'frozen.yaml'
        self.config={name:{'ros__parameters':dict(use_sim_time=True)} for _,name in nav_launch.NODES}
        self.config.update(global_costmap=dict(global_costmap={'ros__parameters':dict(use_sim_time=True,footprint='[[.6,.4],[-.6,.4],[-.6,-.4],[.6,-.4]]',observation_sources='scan')}),local_costmap=dict(local_costmap={'ros__parameters':dict(use_sim_time=True)}))
        self.config['controller_server']['ros__parameters']['FollowPath']=dict(plugin='nav2_mppi_controller::MPPIController',motion_model='Omni',cost_weight=3.81)
        self.config['amcl']={'ros__parameters':{'min_particles':100}}
        self.config['route_server']={'ros__parameters':{'graph_filepath':'old'}}
    def save(self):
        import yaml
        self.source.write_text(yaml.safe_dump(self.config),encoding='utf8')
        Path(str(self.source)+'.sha256').write_text(hashlib.sha256(self.source.read_bytes()).hexdigest()+'  frozen.yaml')
    def test_frozen_navigation_inputs_match_provenance(self):
        root=Path(nav_launch.__file__).parents[1]/'config'
        manifest=json.loads((root/'configuration.json').read_bytes())
        nav_launch.verified_parameters(root/'navigation.yaml')
        for path in (root/'navigation.yaml', root.parents[1]/'mapping/fastlio/fastlio.yaml', m.SHARED_DIR/'scan_projection.py'):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), manifest[path.stem+'_sha256'])

    def test_cmu_sources_accept_transformed_virtual_scan_height(self):
        config = nav_launch.verified_parameters(Path(nav_launch.__file__).parents[1]/'config/navigation.yaml')
        for name in ('global_costmap', 'local_costmap'):
            layer = config[name][name]['ros__parameters']['obstacle_layer']
            for key, topic in [('scan', '/measured_hits'), ('ground', '/measured_ground')]:
                with self.subTest(costmap=name, source=key):
                    source = layer[key]
                    self.assertEqual(source['topic'], topic)
                    self.assertTrue(source['clearing'])
                    self.assertEqual(source['marking'], key == 'scan')
                    # Nav2 filters after transforming virtual_scan into map or odom.
                    self.assertLessEqual(source['min_obstacle_height'], .388)
                    self.assertGreaterEqual(source['max_obstacle_height'], .40)

    def test_automatic_navigation_uses_mppi_footprint_checks(self):
        config = nav_launch.verified_parameters((Path(nav_launch.__file__).parents[1]/'config/navigation.yaml'))
        self.assertEqual(config['controller_server']['ros__parameters']['FollowPath']['plugin'],
                         'nav2_mppi_controller::MPPIController')
        follow = config['controller_server']['ros__parameters']['FollowPath']
        self.assertIn('CostCritic', follow['critics'])
        for key in ('CostCritic', 'TrajectoryValidator'):
            self.assertTrue(follow[key]['consider_footprint'])
        self.assertNotIn('collision_monitor', config)
        self.assertNotIn('collision_monitor', nav_launch.MANAGED)
        self.assertNotIn('collision_monitor', config['lifecycle_manager']['ros__parameters']['node_names'])

    def test_digest_is_mandatory_and_mismatch_rejected(self):
        self.save();self.assertEqual(nav_launch.verified_parameters(self.source),self.config)
        self.source.write_text('changed')
        with self.assertRaisesRegex(ValueError,'摘要'):nav_launch.verified_parameters(self.source)
        Path(str(self.source)+'.sha256').unlink()
        with self.assertRaises(FileNotFoundError):nav_launch.verified_parameters(self.source)
    def test_only_paths_clock_and_owned_lifecycles_change(self):
        frozen=copy.deepcopy(self.config)
        result=nav_launch.normalize(self.config,self.root,self.source,[])
        self.assertEqual(self.config,frozen)
        self.assertNotIn('amcl',result);self.assertNotIn('route_server',result)
        self.assertEqual(result['controller_server']['ros__parameters']['FollowPath'],frozen['controller_server']['ros__parameters']['FollowPath'])
        self.assertEqual(result['global_costmap']['global_costmap']['ros__parameters']['footprint'],frozen['global_costmap']['global_costmap']['ros__parameters']['footprint'])
        self.assertFalse(result['global_costmap']['global_costmap']['ros__parameters']['use_sim_time'])
        self.assertEqual(result['map_server']['ros__parameters']['yaml_filename'],str(self.root/'map.yaml'))
        self.assertEqual(result['lifecycle_manager']['ros__parameters']['node_names'],nav_launch.MANAGED)
    def test_missing_nodes_and_invalid_behavior_tree_fail_before_launch(self):
        del self.config['controller_server'];self.save()
        with self.assertRaisesRegex(ValueError,'controller_server'):nav_launch.verified_parameters(self.source)
        self.config['bt_navigator']['ros__parameters']['default_nav_to_pose_bt_xml']='/old/share/nav2_bt_navigator/behavior_trees/custom.xml'
        with self.assertRaisesRegex(ValueError,'custom.xml'):nav_launch.normalize(self.config,self.root,self.source,[])
    def test_lattice_relocation_requires_exact_recorded_source_hash(self):
        rel=Path('share/nav2_smac_planner/lattice_primitives/omni.json')
        lattice=self.root/'ros'/rel;lattice.parent.mkdir(parents=True);lattice.write_bytes(b'original primitives')
        self.config['planner_server']['ros__parameters']['lattice_filepath']='/old/.local/share/as2/ros/'+rel.as_posix()
        (self.root/'configuration.json').write_text(json.dumps(dict(lattice_sha256=hashlib.sha256(lattice.read_bytes()).hexdigest())))
        result=nav_launch.normalize(self.config,self.root,self.source,[self.root/'ros'])
        self.assertEqual(result['planner_server']['ros__parameters']['lattice_filepath'],str(lattice.resolve()))
        lattice.write_bytes(b'changed primitives')
        with self.assertRaisesRegex(ValueError,'冻结配置'):nav_launch.normalize(self.config,self.root,self.source,[self.root/'ros'])

    def test_as2_trees_have_distinct_entry_points_and_goal_policies(self):
        from xml.etree import ElementTree
        ids = {'NavigateToPoseWReplanningAndRecovery'}
        for name, planner, checker in [('navigate.xml', 'GridBased', 'goal_checker'),
                                       ('navigate-free.xml', 'FreeHeading', 'position_checker')]:
            root = ElementTree.parse(Path(nav_launch.__file__).parents[1]/'config'/name).getroot()
            entry = root.get('main_tree_to_execute')
            self.assertTrue(entry)
            self.assertNotIn(entry, ids)
            ids.add(entry)
            self.assertEqual([bt.get('ID') for bt in root.findall('BehaviorTree')], [entry])
            self.assertEqual(root.find('.//PlannerSelector').get('default_planner'), planner)
            self.assertEqual(root.find('.//FollowPath').get('goal_checker_id'), checker)

    def test_behavior_tree_resolves_to_installed_native_prefix(self):
        rel=Path('share/nav2_bt_navigator/behavior_trees/navigate.xml')
        tree=self.root/'ros'/rel;tree.parent.mkdir(parents=True);tree.write_text('<root/>')
        self.config['bt_navigator']['ros__parameters']['default_nav_to_pose_bt_xml']='/old/.local/share/as2/ros/'+rel.as_posix()
        result=nav_launch.normalize(self.config,self.root,self.source,[self.root/'ros'])
        self.assertEqual(result['bt_navigator']['ros__parameters']['default_nav_to_pose_bt_xml'],str(tree.resolve()))


if __name__=='__main__':unittest.main()
