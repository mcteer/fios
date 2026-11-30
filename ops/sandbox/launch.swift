import Foundation
import Virtualization

// The native broker supplies verified artifacts and an inherited control pipe.
enum LaunchError: Error {
    case invalidArguments
    case missingControlPipe
}

func port(_ name: String, output: FileHandle) -> VZVirtioConsolePortConfiguration {
    let device = VZVirtioConsolePortConfiguration()
    device.name = name
    device.attachment = VZFileHandleSerialPortAttachment(fileHandleForReading: nil, fileHandleForWriting: output)
    return device
}

func disk(_ path: String) throws -> VZVirtioBlockDeviceConfiguration {
    let attachment = try VZDiskImageStorageDeviceAttachment(url: URL(fileURLWithPath: path), readOnly: true)
    return VZVirtioBlockDeviceConfiguration(attachment: attachment)
}

func configuration(_ arguments: [String]) throws -> VZVirtualMachineConfiguration {
    guard arguments.count == 4 else { throw LaunchError.invalidArguments }
    var info = stat()
    guard fstat(3, &info) == 0, info.st_mode & S_IFMT == S_IFIFO else {
        throw LaunchError.missingControlPipe
    }

    let boot = VZLinuxBootLoader(kernelURL: URL(fileURLWithPath: arguments[1]))
    boot.commandLine = "root=/dev/vda ro rootwait=10 init=/opt/fios/init console=hvc0 panic=0"
    let config = VZVirtualMachineConfiguration()
    config.bootLoader = boot
    config.cpuCount = 1
    config.memorySize = 512 * 1024 * 1024
    config.storageDevices = try [disk(arguments[2]), disk(arguments[3])]
    let console = VZVirtioConsoleDeviceConfiguration()
    console.ports.maximumPortCount = 2
    console.ports[0] = port("fios.output", output: .standardOutput)
    console.ports[1] = port("fios.completion", output: FileHandle(fileDescriptor: 3, closeOnDealloc: false))
    config.consoleDevices = [console]
    let diagnostic = VZVirtioConsoleDeviceSerialPortConfiguration()
    diagnostic.attachment = VZFileHandleSerialPortAttachment(
        fileHandleForReading: nil, fileHandleForWriting: .standardError)
    config.serialPorts = [diagnostic]
    try config.validate()
    return config
}

func report(_ message: String) {
    FileHandle.standardError.write(Data((message + "\n").utf8))
}

final class Lifetime: NSObject, VZVirtualMachineDelegate {
    private var requestedExit: Int32?

    func stop(_ vm: VZVirtualMachine, status: Int32) {
        guard requestedExit == nil else { return }
        requestedExit = status
        guard vm.canStop else { exit(status) }
        // Bound the stop callback as well, including an unresponsive guest.
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { exit(status) }
        vm.stop { error in exit(error == nil ? status : 1) }
    }

    func guestDidStop(_ virtualMachine: VZVirtualMachine) {
        exit(requestedExit ?? 0)
    }

    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        report("Guest stopped with a virtualization error.")
        exit(1)
    }
}

do {
    let parent = getppid()
    guard parent > 1 else { throw LaunchError.invalidArguments }
    let vm = try VZVirtualMachine(configuration: configuration(CommandLine.arguments))
    let lifetime = Lifetime()
    vm.delegate = lifetime
    // The VM is a dedicated process. The broker still owns cancellation,
    // watchdog reconciliation and disposal of the per-run artifacts.
    signal(SIGTERM, SIG_IGN)
    signal(SIGINT, SIG_IGN)
    let signals = [SIGTERM, SIGINT].map { code in
        let source = DispatchSource.makeSignalSource(signal: code, queue: .main)
        source.setEventHandler { lifetime.stop(vm, status: 130) }
        source.resume()
        return source
    }
    vm.start { result in
        if case .failure = result {
            report("Guest start failed.")
            exit(1)
        }
    }
    let watcher = DispatchSource.makeTimerSource(queue: .main)
    watcher.schedule(deadline: .now() + .milliseconds(250), repeating: .milliseconds(250))
    watcher.setEventHandler {
        if getppid() != parent { lifetime.stop(vm, status: 130) }
    }
    watcher.resume()
    DispatchQueue.main.asyncAfter(deadline: .now() + 60) {
        withExtendedLifetime((signals, watcher)) { lifetime.stop(vm, status: 124) }
    }
    dispatchMain()
} catch {
    report("Guest configuration rejected.")
    exit(2)
}
