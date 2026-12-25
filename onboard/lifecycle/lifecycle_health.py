"""Navigation readiness probes. Never issue control or lifecycle commands."""


class NavigationHealth:
    def _initial(self):
        result = dict(phase='localizing', error='', requirements=self.missing, components={})
        if self.odometry_filter:
            result['odometryFilter'] = self.odometry_filter
        if self.missing:
            result['message'] = '；'.join(self.missing)
        return result

    def _failed(self):
        status = dict(self.status, phase='error', localization={}, error=self.failure or 'Navigation stack closed')
        if not self.closed and self.status.get('localization'):
            locator = dict(self.processes.children).get('nav_localization')
            if locator and locator.poll() is None:
                status['localization'] = self._localization(locator.pid)
        return status

    def _observe(self, result, pids):
        components = result['components']
        result['driverPid'] = pids.get('nav_driver')
        result['localization'] = self._localization(pids.get('nav_localization'))
        localized = result['localization'].get('localized')
        if 'nav_localization' in components:
            components['nav_localization']['phase'] = 'ready' if localized else 'waiting'

    def _check_health(self, result, pids):
        localized = result['localization'].get('localized')
        components = result["components"]
        if self.history_args:
            components['history'] = self._history()

        if localized and self.native is None:
            self.job = self.worker.submit(self._launch_native)
        elif self.native is not None:
            state = self.native.snapshot()
            if state.get('exited'):
                result['exited'] = state['exited']
                return
            result.update(state)
        components['nav2'] = dict(phase='ready' if result['phase'] == 'ready' else 'waiting')
        ready = localized and not self.missing
        if self.recovery:
            driver = self.nav.driver
            if driver.get('processId') == pids.get('nav_driver') and driver.get('enabled') is False:
                self.idle_driver = driver['processId']
            drive_ready = self.idle_driver is not None and self.idle_driver == pids.get('nav_driver')
            if 'nav_driver' in components:
                components['nav_driver']['phase'] = 'ready' if drive_ready else 'waiting'
            perception = self.nav.perception
            sensing = (perception.get('processId') == pids.get('nav_perception')
                       and perception.get('frames', 0) > 0)
            if self.scan_config:
                stamp = perception.get('scanStamp')
                sensing = sensing and stamp is not None and stamp != self.previous_scan
            components['nav_perception']['phase'] = 'ready' if sensing else 'waiting'
            if not sensing and perception.get('error'):
                components['nav_perception']['error'] = perception['error']
            ready = ready and drive_ready and sensing
            if self.scan_config:
                # Check the same data endpoints that ScanController consumes.
                for name, topic in [('scan_planner_node', 'fused'), ('closed_loop_controller', 'tracking')]:
                    found = self.nav.node.count_publishers('/as2_scan/' + topic) == 1
                    if name == 'scan_planner_node':
                        # As in ScanController, observe the consumer's fused lidar stamp,
                        # not just DDS discovery or the upstream cloud publication.
                        found = found and self.nav.fused_ns is not None
                        if found and self.native and self.native.transform_tolerance is not None:
                            age = (self.nav.node.get_clock().now().nanoseconds - self.nav.fused_ns) * 1e-9
                            found = 0 <= age <= self.native.transform_tolerance
                    components[name]['phase'] = 'ready' if found else 'waiting'
                    if name == 'scan_planner_node' and not found:
                        components[name]['error'] = '等待 SCAN 融合当前雷达数据'
                    ready = ready and found
        if result['phase'] == 'ready' and not ready:
            result['phase'] = 'localizing'

    def _localization(self, pid):
        current = self.nav.localization
        if self.recovery and current.get('processId') != pid:
            return {}
        localized = (current.get('mapId') == self.map_id and current.get('localized') is True
                     and self.frame_available())
        return dict(current, localized=localized)

    def _waiting(self, result):
        result['components'] = {k: dict(v) for k, v in self.status['components'].items()}
        for name in self.replacing | {'nav2'}:
            if name in result['components']:
                result['components'][name] = dict(phase='recovering' if self.incident.first else 'waiting')
        if 'nav_localization' not in self.replacing:
            child = dict(self.processes.children).get('nav_localization')
            if child and child.poll() is None:
                result['localization'] = self._localization(child.pid)
        return result
