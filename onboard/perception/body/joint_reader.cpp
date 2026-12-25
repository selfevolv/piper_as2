#include <rclcpp/rclcpp.hpp>
#include <unitree_hg/msg/low_state.hpp>
#include <sys/socket.h>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <system_error>

// Same local datagram as nav_joints.py: <Q12f on the little-endian Orin.
struct Sample {
  std::uint64_t stamp;
  float positions[12];
};
static_assert(sizeof(Sample) == 56 && offsetof(Sample, positions) == 8);
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__);

int main(int argc, char **argv) {
  using State = unitree_hg::msg::LowState;
  if (argc != 2) return 2;
  if (std::strcmp(argv[1], "--check") == 0) {
    return rosidl_typesupport_cpp::get_message_type_support_handle<State>() ? 0 : 1;
  }
  const int fd = std::stoi(argv[1]);
  rclcpp::init(1, argv);
  auto options = rclcpp::NodeOptions().start_parameter_services(false)
                     .start_parameter_event_publisher(false);
  auto node = std::make_shared<rclcpp::Node>("as2_joint_reader", options);
  bool have_tick = false;
  std::uint32_t last = 0;
  auto receive = [&](State::ConstSharedPtr state, const rclcpp::MessageInfo &info) {
    const auto ns = info.get_rmw_message_info().source_timestamp;
    const std::uint32_t delta = state->tick - last;
    if (ns <= 0 || (have_tick && (delta == 0 || delta >= 0x80000000u))) return;
    last = state->tick;
    have_tick = true;
    Sample sample{};
    sample.stamp = ns;
    for (unsigned i = 0; i < 12; ++i) sample.positions[i] = state->motor_state[i].q;
    if (send(fd, &sample, sizeof(sample), MSG_DONTWAIT | MSG_NOSIGNAL) < 0 &&
        errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
      if (errno == ECONNREFUSED || errno == EPIPE) {
        // The parent closes its socket before terminating the reader.
        rclcpp::shutdown();
        return;
      }
      throw std::system_error(errno, std::generic_category(), "joint datagram");
    }
  };
  auto sub = node->create_subscription<State>("/lowstate", rclcpp::SensorDataQoS(), receive);
  rclcpp::spin(node);
  rclcpp::shutdown();
}
