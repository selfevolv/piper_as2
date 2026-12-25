"""Recovery domains for the onboard navigation pipeline."""


class NavigationDependencies:
    # These sources share an odometry frame. Replacing one invalidates its consumers.
    odometry = frozenset({'sensor_clock', 'fastlio_mapping', 'nav_reference',
                          'as2_ekf', 'nav_factory', 'nav_sensors'})
    control = frozenset({'scan_planner_node', 'closed_loop_controller', 'nav_driver'})

    def invalidates_pose(self, name):
        return name in self.odometry or name == 'nav_localization'

    def affected(self, name, commands):
        if name in self.odometry:
            return set(commands)
        return {name} | self.control.intersection(commands)
