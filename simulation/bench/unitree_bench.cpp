// Headless adapter for unitree_mujoco/simulate. stdin/stdout carry policy inputs,
// sensor observations and scoring data. SDK2 owns the actual motor/state transport.
#include "unitree_sdk2_bridge.h"
#include <future>
#include <atomic>
#include <array>
#include <vector>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <sstream>
#include <unistd.h>
#include <net/if.h>

namespace {
mjModel *m;
mjData *d;
mjtNum *ctrlnoise = nullptr;
using Seconds = std::chrono::duration<double>;
constexpr double syncMisalign = .1, simRefreshFraction = .7;
constexpr int rays = 360 * 128, batch = rays / 20;
double directions[rays * 3], depth[rays], sensors[21][9];
int hits[batch];
FILE *output;

void write(const double *data, size_t count) {
    if (fwrite(data, sizeof(double), count, output) != count) std::exit(2);
}
void receive(double *data, size_t count) {
    if (fread(data, sizeof(double), count, stdin) != count) std::_Exit(feof(stdin) ? 0 : 2);
}

// Use MuJoCo's native mesh BVH for large static box sets. Keep the collision
// model untouched. Only the moving crate needs synchronizing between worlds.
struct ScanWorld {
    mjModel *model = nullptr;
    mjData *data = nullptr;
    ScanWorld() {
        if (m->ngeom < 1000) return;
        std::ostringstream vertices, faces;
        vertices.precision(17);
        int first = 0;
        for (int i=0; i<m->ngeom; ++i) {
            if (m->geom_group[i] != 5 || m->geom_bodyid[i] || m->geom_type[i] != mjGEOM_BOX) continue;
            auto p = m->geom_pos + 3*i, s = m->geom_size + 3*i;
            for (int z : {-1, 1})
                for (int a : {0, 1, 3, 2})
                    vertices << p[0]+((a&1) ? s[0] : -s[0]) << ' ' << p[1]+((a&2) ? s[1] : -s[1])
                             << ' ' << p[2]+z*s[2] << ' ';
            for (int k : {0,2,1, 0,3,2, 4,5,6, 4,6,7, 0,1,5, 0,5,4, 1,2,6, 1,6,5,
                          2,3,7, 2,7,6, 3,0,4, 3,4,7}) faces << first+k << ' ';
            first += 8;
        }
        if (!first) return;
        std::string xml = "<mujoco><asset><mesh name='walls' vertex='" + vertices.str() +
            "' face='" + faces.str() + "'/></asset><worldbody>"
            "<geom type='plane' size='0 0 .05'/><geom type='mesh' mesh='walls'/>"
            "<body mocap='true'><geom type='box' size='.34 .34 .5'/></body></worldbody></mujoco>";
        char error[512]{};
        auto spec = mj_parseXMLString(xml.c_str(), nullptr, error, sizeof(error));
        if (!spec) throw std::runtime_error(error);
        model = mj_compile(spec, nullptr);
        if (!model) throw std::runtime_error(mjs_getError(spec));
        mj_deleteSpec(spec);
        data = mj_makeData(model);
        update();
    }
    void update() {
        if (data) {
            mju_copy3(data->mocap_pos, d->mocap_pos);
            mj_forward(model, data);
        }
    }
};

namespace mj {
struct Simulate {
    using Clock = std::chrono::steady_clock;
    std::atomic<bool> exitrequest{false};
    std::recursive_mutex mtx;
    bool run = true, speed_changed = true;
    double percentRealTime[1]{100.}, refresh_rate = 60., measured_slowdown = 0.;
    double ctrl_noise_std = 0., ctrl_noise_rate = 0.;
    int real_time_index = 0;
    ScanWorld scan;
    G1Bridge bridge{m, d};
    unitree::robot::g1::publisher::LowCmd command;
    unitree::robot::g1::subscription::LowState state;
    int body = mj_name2id(m, mjOBJ_BODY, "base_link");
    int floor = mj_name2id(m, mjOBJ_GEOM, "floor");
    int vel = sensor("body_velocity"), gyro = sensor("imu_gyro"), acc = sensor("imu_acc");
    int tick = 0, contacts = 0;
    int sensor(const char *name) {
        int index = mj_name2id(m, mjOBJ_SENSOR, name);
        if (index < 0) throw std::runtime_error(name);
        return m->sensor_adr[index];
    }

    void policy() {
        mj_forward(m, d);
        double observation[31];
        auto until = Clock::now() + std::chrono::seconds(3);
        while (true) {
            bridge.run();
            std::lock_guard<std::mutex> lock(state.mutex_);
            auto &s = state.msg_;
            if (s.tick() == unsigned(tick) && s.imu_state().quaternion()[0] != 0) {
                for (int i = 0; i < 12; ++i) {
                    observation[i] = s.motor_state()[i].q();
                    observation[12+i] = s.motor_state()[i].dq();
                }
                std::copy_n(s.imu_state().quaternion().begin(), 4, observation+24);
                std::copy_n(s.imu_state().gyroscope().begin(), 3, observation+28);
                break;
            }
            if (Clock::now() > until) throw std::runtime_error("SDK2 LowState timeout");
        }
        write(observation, 31);
        fflush(output);
        double target[38];
        receive(target, 38);
        if (target[36] != d->mocap_pos[0] || target[37] != d->mocap_pos[1]) {
            std::copy_n(target+36, 2, d->mocap_pos);
            if (pending.valid()) pending.get();
            scan.update();
        }
        publish(target);
    }

    void publish(const double *target, const double *dq=nullptr, const double *ff=nullptr) {
        while (!command.trylock()) std::this_thread::yield();
        auto &msg = command.msg_;
        msg.reserve()[0] = tick + 1;
        for (int i = 0; i < 12; ++i) {
            auto &motor = msg.motor_cmd()[i];
            motor.mode() = 1;
            motor.q() = target[i];
            motor.kp() = target[i+12];
            motor.kd() = target[i+24];
            if (dq) motor.dq() = dq[i];
            if (ff) motor.tau() = ff[i];
        }
        command.unlockAndPublish();
        auto until = Clock::now() + std::chrono::seconds(3);
        while (true) {
            std::lock_guard<std::mutex> lock(bridge.lowcmd->mutex_);
            if (bridge.lowcmd->msg_.reserve()[0] == unsigned(tick+1)) break;
            if (Clock::now() > until) throw std::runtime_error("SDK2 LowCmd timeout");
        }
    }

    // Fixed-window LowCmd replay uses the same SDK2 HG bridge as the policy.
    // No simulated state is published to ROS or returned to the command source.
    void replay() {
        double header[2];
        receive(header, 2);
        if (m->nq != 19 || m->nv != 18 || std::any_of(m->actuator_biastype, m->actuator_biastype+m->nu, [](int v){return v != mjBIAS_NONE;}))
            throw std::runtime_error("AS2 torque model required");
        for (int n=0; n<header[0]; ++n) {
            mj_resetData(m, d);
            receive(d->qpos, m->nq);
            receive(d->qvel, m->nv);
            for (int j=0; j<header[1]; ++j, ++tick) {
                double target[60];
                receive(target, 60);
                mj_forward(m, d);
                publish(target, target+36, target+48);
                bridge.run();
                mj_step(m, d);
                write(d->qpos, m->nq);
                write(d->qvel, m->nv);
            }
        }
        fflush(output);
    }

    // The ray model owns separate MuJoCo data. Snapshot each 5 ms beam
    // group before the next dynamics step, then join before reusing buffers.
    std::future<void> pending;
    double origin[3], rotated[batch*3];

    // Independent scoring stream at 200 Hz. No estimator subscribes to it.
    int feet[4] = {mj_name2id(m, mjOBJ_BODY, "FL_foot"), mj_name2id(m, mjOBJ_BODY, "FR_foot"),
                   mj_name2id(m, mjOBJ_BODY, "RL_foot"), mj_name2id(m, mjOBJ_BODY, "RR_foot")};
    double truth[20][22]{};
    // Only the upper face of a load-bearing geom can support a foot.
    // Riser strikes, wall contacts and non-foot contacts remain collisions.
    bool support(const mjContact &c, int a) const {
        const int g = c.geom[a];
        if (g == floor) return true;
        if (g < 0 || m->geom_group[g] != 5) return false;
        const char *name = mj_id2name(m, mjOBJ_GEOM, g);
        if (!name || std::string(name).find("support_") != 0) return false;
        const auto *r = d->geom_xmat+9*g;
        if (m->geom_type[g] == mjGEOM_MESH) {
            const int mesh = m->geom_dataid[g];
            const auto *v = m->mesh_vert + 3*m->mesh_vertadr[mesh];
            // At a convex ridge MuJoCo returns a combination of the two
            // incident normals. Only consider faces touching this contact.
            double offset[3], localPoint[3];
            mju_sub3(offset, c.pos, d->geom_xpos+3*g);
            mju_mulMatTVec3(localPoint, r, offset);
            struct Face { const int *indices; std::array<double,3> n; };
            std::vector<Face> tops;
            for (int j=0; j<m->mesh_facenum[mesh]; ++j) {
                const auto *f = m->mesh_face + 3*(m->mesh_faceadr[mesh]+j);
                double u[3], w[3], local[3], normal[3];
                for (int k=0; k<3; ++k) {
                    u[k] = v[3*f[1]+k]-v[3*f[0]+k];
                    w[k] = v[3*f[2]+k]-v[3*f[0]+k];
                }
                mju_cross(local, u, w);
                mju_normalize3(local);
                mju_mulMatVec3(normal, r, local);
                if (normal[2] <= 1e-6) continue; // Exclude vertical sides, including mesh roundoff.
                const double b = (a ? -1 : 1)*mju_dot3(c.frame, normal);
                if (b > .999) return true;
                // Contact position bisects the two surface points.
                double delta[3];
                for (int k=0; k<3; ++k) delta[k] = localPoint[k]-v[3*f[0]+k];
                if (std::abs(mju_dot3(local, delta)) > .5*std::abs(c.dist)+1e-6) continue;
                for (const auto &face : tops) {
                    int shared = 0;
                    for (int k=0; k<3; ++k)
                        shared += std::find(f, f+3, face.indices[k]) != f+3;
                    if (shared != 2) continue;
                    // Require the contact normal to be inside the positive
                    // cone, not merely close to the average of two normals.
                    const double *n = face.n.data();
                    double cosine = mju_dot3(n, normal);
                    double h = (a ? -1 : 1)*mju_dot3(c.frame, n);
                    double left = h-b*cosine, right = b-h*cosine;
                    if (left <= 0 || right <= 0) continue;
                    double blend[3];
                    for (int k=0; k<3; ++k) blend[k] = left*n[k]+right*normal[k];
                    if (mju_normalize3(blend) > 1e-12 &&
                        (a ? -1 : 1)*mju_dot3(c.frame, blend) > .999)
                        return true;
                }
                tops.push_back({f, {normal[0],normal[1],normal[2]}});
            }
            return false;
        }
        double up[] = {r[2], r[5], r[8]};
        return (a ? -1 : 1)*mju_dot3(c.frame, up) > .999;
    }

    void scoreSample(int i) {
        auto *row = truth[i];
        auto *r = d->xmat+9*body;
        mju_copy3(row, d->xpos+3*body);
        row[3] = atan2(r[7], r[8]);
        row[4] = atan2(-r[6], hypot(r[7], r[8]));
        row[5] = atan2(r[3], r[0]);
        for (int j=0; j<4; ++j) {
            auto *foot = row+6+3*j;
            mju_copy3(foot, d->xpos+3*feet[j]);
            foot[2] = row[18+j] = 0;
            for (int k=0; k<d->ncon; ++k) {
                auto *g = d->contact[k].geom;
                for (int a : {0,1})
                    if (support(d->contact[k], a) && g[1-a] >= 0 && m->geom_bodyid[g[1-a]] == feet[j]) {
                        foot[2] = 1;
                        // Tangential speed of the material point touching the fixed floor.
                        double twist[6], arm[3], tangent[3];
                        mj_objectVelocity(m, d, mjOBJ_XBODY, feet[j], twist, 0);
                        mju_sub3(arm, d->contact[k].pos, d->xpos+3*feet[j]);
                        mju_cross(tangent, twist, arm);
                        row[18+j] = hypot(twist[3]+tangent[0], twist[4]+tangent[1]);
                    }
            }
        }
    }

    void sample(int i) {
        if (pending.valid()) pending.get();
        auto *s = sensors[i];
        std::copy_n(d->sensordata+vel, 3, s);
        std::copy_n(d->sensordata+gyro, 3, s+3);
        std::copy_n(d->sensordata+acc, 3, s+6);
        if (i == 20) return;
        scoreSample(i);
        const mjtByte group[] = {0,0,0,0,0,1};
        for (int j=0; j<batch; ++j)
            mju_mulMatVec3(rotated+3*j, d->xmat+9*body, directions+3*(batch*i+j));
        if (scan.data) {
            mju_copy3(origin, d->xpos+3*body);
            pending = std::async(std::launch::async, [this, i] {
                mj_multiRay(scan.model, scan.data, origin, rotated, nullptr, true, -1, hits,
                            depth+batch*i, nullptr, batch, 15.);
            });
        } else
            mj_multiRay(m, d, d->xpos+3*body, rotated, group, true, body, hits,
                        depth+batch*i, nullptr, batch, 15.);
    }

    void beforeStep() {
        speed_changed = true; // use upstream single-step branch, pace at Nav2 boundary
        if (tick % 20 == 0) policy();
        bridge.run();
    }

    void AddToHistory() {
        if (tick >= 2000 && tick % 5 == 0) sample((tick % 100)/5);
        for (int k=0; k<d->ncon; ++k) {
            const auto &c = d->contact[k];
            for (int a : {0, 1}) {
                int g = c.geom[a], other = c.geom[1-a];
                if (g < 0 || m->geom_group[g] != 5 || g == floor) continue;
                if (other >= 0 && support(c, a) &&
                    std::find(feet, feet+4, m->geom_bodyid[other]) != feet+4) continue;
                if (contacts == 0 && other >= 0 && mj_id2name(m,mjOBJ_GEOM,g))
                    fprintf(stderr, "contact t=%.3f surface=%s body=%s xyz=(%.4f %.4f %.4f) normal=(%.3f %.3f %.3f)\n",
                            d->time, mj_id2name(m,mjOBJ_GEOM,g), mj_id2name(m,mjOBJ_BODY,m->geom_bodyid[other]),
                            c.pos[0],c.pos[1],c.pos[2],c.frame[0],c.frame[1],c.frame[2]);
                ++contacts;
            }
        }
        ++tick;
        if (tick == 2000) contacts = 0;
        if (tick < 2000 || tick % 100) return;
        mj_forward(m, d);
        sample(20);
        const double *r = d->xmat+9*body;
        double score[] = {d->qpos[0], d->qpos[1], atan2(r[3], r[0]), double(contacts), double(tick)};
        write(score, 5);
        write(sensors[0], 21*9);
        if (tick > 2000) {
            write(depth, rays);
            write(truth[0], 20*22);
        }
        fflush(output);
        contacts = 0;
    }
};
}
#include "physics.inc"
}

int main(int argc, char **argv) {
    if (argc != 2 || !getenv("AS2_NAV_BENCH") || std::string(getenv("AS2_NAV_BENCH")) != "1") return 2;
    auto *net = if_nameindex();
    if (!net || !net[0].if_name || std::string(net[0].if_name) != "lo" || net[1].if_name) return 3;
    if_freenameindex(net);
    output = fdopen(dup(STDOUT_FILENO), "wb");
    dup2(STDERR_FILENO, STDOUT_FILENO);
    char error[1024]{};
    m = mj_loadXML(argv[1], nullptr, error, sizeof(error));
    if (!m) throw std::runtime_error(error);
    if (m->nu != 12 || m->nmocap != 1 || m->opt.timestep != .001) return 4;
    d = mj_makeData(m);
    d->qpos[2] = .39;
    for (int i=0; i<12; ++i) d->qpos[m->jnt_qposadr[m->actuator_trnid[2*i]]] = i%3 == 1 ? .75 : i%3 == 2 ? -1.5 : 0.;
    bool replay = getenv("AS2_REPLAY_LOWCMD") != nullptr;
    if (!replay) receive(directions, rays*3);
    param::config.robot = "as2";
    if (param::ResolveIdlType("as2", m->nu, param::IDL_AUTO) != param::IDL_HG) return 5;
    unitree::robot::ChannelFactory::Instance()->Init(102, "lo");
    std::cerr << "unitree_mujoco PhysicsLoop AS2 unitree_hg lo domain 102 MuJoCo " << mj_versionString() << '\n';
    mj::Simulate sim;
    if (replay) sim.replay();
    else PhysicsLoop(sim);
}
