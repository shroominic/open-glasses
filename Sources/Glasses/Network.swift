import Darwin
import Foundation

struct Interface: Identifiable, Equatable {
  let name: String
  let host: String
  var id: String { host }
  var label: String {
    host == "127.0.0.1" ? "This Mac only" : "\(name)  ·  \(host)"
  }

  static func available() -> [Interface] {
    var result: [Interface] = []
    var first: UnsafeMutablePointer<ifaddrs>?
    if getifaddrs(&first) == 0, let first {
      defer { freeifaddrs(first) }
      for entry in sequence(first: first, next: { $0.pointee.ifa_next }) {
        let item = entry.pointee
        guard let addr = item.ifa_addr, addr.pointee.sa_family == AF_INET,
          item.ifa_flags & UInt32(IFF_UP) != 0
        else { continue }
        let name = String(cString: item.ifa_name)

        var value = [CChar](repeating: 0, count: Int(NI_MAXHOST))
        guard
          getnameinfo(
            addr, socklen_t(addr.pointee.sa_len), &value,
            socklen_t(value.count), nil, 0, NI_NUMERICHOST) == 0
        else { continue }
        let host = String(cString: value)
        if name.hasPrefix("utun"), isTailnet(host) {
          result.append(Interface(name: "Tailscale", host: host))
          continue
        }
        guard (name.hasPrefix("en") || name.hasPrefix("bridge")) && isPrivate(host) else {
          continue
        }
        result.append(Interface(name: name, host: host))
      }
    }
    func rank(_ item: Interface) -> Int {
      item.name == "en0" ? 0 : item.name == "Tailscale" ? 2 : 1
    }
    result.sort { rank($0) < rank($1) }
    return result + [Interface(name: "lo0", host: "127.0.0.1")]
  }

  static func isTailnet(_ address: String) -> Bool {
    let ip = address.split(separator: ".").compactMap { UInt8($0) }
    return ip.count == 4 && ip[0] == 100 && (64...127).contains(ip[1])
  }

  static func isPrivate(_ address: String) -> Bool {
    let ip = address.split(separator: ".").compactMap { UInt8($0) }
    guard ip.count == 4 else { return false }
    return ip[0] == 10 || (ip[0] == 192 && ip[1] == 168)
      || (ip[0] == 172 && (16...31).contains(ip[1]))
  }
}
