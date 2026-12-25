"""Shared allowlist for the offline launcher and ROS process supervisor."""
import sys


def profiles(lyrical):
    interfaces = ('<Transport>udp6</Transport><Interfaces><NetworkInterface name="lo"/></Interfaces>'
                  if lyrical else "")
    peer = "::1" if lyrical else "127.0.0.1"
    # Spread discovery replies at startup and bound the initial burst of
    # large reliable JT128 samples. Keep the original RTPS fragment size.
    replay = ('<Internal><HeartbeatInterval minsched="5 ms" max="10 ms">10 ms</HeartbeatInterval>'
              '<NackDelay>300 us</NackDelay><AutoReschedNackDelay>5 ms</AutoReschedNackDelay>'
              '<SPDPResponseMaxDelay>150 ms</SPDPResponseMaxDelay>'
              '<BurstSize><MaxInitTransmit>25</MaxInitTransmit><MaxRexmit>128 KiB</MaxRexmit></BurstSize>'
              '</Internal>'
              if lyrical else "")
    prefix = (f'<CycloneDDS><Domain><General>{interfaces}<AllowMulticast>false</AllowMulticast></General>'
              f'<Discovery><ParticipantIndex>auto</ParticipantIndex><Peers><Peer Address="{peer}"/>'
              '</Peers></Discovery>')
    end = "</Domain></CycloneDDS>"
    return prefix+end, prefix+replay+end


if __name__ == "__main__":
    replay = sys.argv[1] in ("mission", "nav-bench", "check-patrol", "check-manipulation")
    print(profiles(True)[replay])
