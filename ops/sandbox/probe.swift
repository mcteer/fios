import Foundation
import Virtualization

guard CommandLine.arguments.count == 2 else {
    FileHandle.standardError.write(Data("Usage: probe PATH_TO_VERIFIED_KERNEL\n".utf8))
    exit(2)
}

// The feasibility probe boots only a reviewed kernel, with no guest workload or storage.
let config = VZVirtualMachineConfiguration()
let boot = VZLinuxBootLoader(kernelURL: URL(fileURLWithPath: CommandLine.arguments[1]))
boot.commandLine = "console=hvc0 panic=-1"
config.bootLoader = boot
config.cpuCount = 1
config.memorySize = 512 * 1024 * 1024
let console = VZVirtioConsoleDeviceSerialPortConfiguration()
console.attachment = VZFileHandleSerialPortAttachment(
    fileHandleForReading: nil, fileHandleForWriting: FileHandle.standardOutput)
config.serialPorts = [console]

do {
    try config.validate()
} catch {
    FileHandle.standardError.write(Data("VM configuration rejected: \(error)\n".utf8))
    exit(1)
}
let vm = VZVirtualMachine(configuration: config)
vm.start { result in
    switch result {
    case .success:
        FileHandle.standardError.write(Data("VM started\n".utf8))
    case .failure(let error):
        FileHandle.standardError.write(Data("VM start failed: \(error)\n".utf8))
        exit(1)
    }
}
DispatchQueue.main.asyncAfter(deadline: .now() + 8) {
    vm.stop { error in exit(error == nil ? 0 : 1) }
}
dispatchMain()
