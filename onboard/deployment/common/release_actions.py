"""Release steps shared by wired and wireless SSH."""

CHECK_SCRIPTS = """sed -i 's/\\r$//' *.sh
for f in *.sh; do bash -n "$f"; done
python3 -B -c 'import ast,glob; [ast.parse(open(p).read()) for p in glob.glob("*.py")]'
nice -n 10 c++ -std=c++17 -O2 -fPIC -shared -Wl,-z,defs preview.cpp -o libpreview.so $(pkg-config --cflags --libs pcl_octree-1.10 eigen3)
python3 -B -c 'from preview import compress, np; assert compress(np.array([[.03,.03,.03]], dtype="<f4"), .06)'"""


def install(release):
    return f"""
cd ~/as2_platform
exec 8>logs/acquire.lock
flock -n 8
cd {release}
{CHECK_SCRIPTS}
cd ../..
test ! -e current || test -L current
ln -s {release} {release}/link
if test -L current; then
    ln -s "$(readlink current)" {release}/old
    mv -Tf {release}/old previous
fi
mv -Tf {release}/link current
readlink current
"""


def cbf(release):
    return f"""source "$HOME/as2_platform/navigation-current/lyrical-env.sh"
python -B -c 'import cbf_preview, sensor_msgs.msg'
cd ..
ln -s {release} .{release}-link
mv -Tf .{release}-link cbf-preview-current
install -m 644 {release}/as2-cbf-preview.service "$HOME/.config/systemd/user/as2-cbf-preview.service"
systemctl --user daemon-reload
systemctl --user enable as2-cbf-preview.service
mark activate
systemctl --user restart as2-cbf-preview.service
systemctl --user is-active as2-cbf-preview.service"""


ROLLBACK = """exec 8>logs/acquire.lock
flock -n 8
test -L previous && test -d previous || exit 1
ln -s "$(readlink previous)" previous/restore-link
mv -Tf previous/restore-link current
readlink current"""

NAV = """chmod 755 cmu_live
if test -f voxel_reader; then chmod 755 voxel_reader; fi
if test -f joint_reader; then chmod 755 joint_reader; fi
if test -f libas2_scan.so; then chmod 755 scan_planner_node closed_loop_controller; fi
bash verify-navigation.sh
mark activate
bash activate-navigation.sh"""

NAV_ROLLBACK = """cd ~/as2_platform
current=$(readlink navigation-current)
[[ $current =~ ^nav-[0-9a-f]{16}$ && -d $current ]]
cd "$current"
sha256sum -c SHA256SUMS
mark activate
bash activate-navigation.sh --rollback"""
