// Five free tools for making videos, in one program: a voice, an eye, an ear, a writer and lettering. The name it is
// called by says which one it is. They use only what is built into this Mac, and nothing leaves it.
//
// It is called as `<program> card|check|plan|start|look|cancel` with one ToolCall@v1 on stdin, and prints one answer
// in the shapes of `salience.studio.contracts`. When it cannot answer at all it writes one plain line on stderr and
// exits 1.
import Foundation

struct ToolCall<Order: Decodable, Settings: Codable>: Decodable {
  let order: Order?
  let option: Option<Settings>?
  let key: String?
  let job_id: String?
  let out_dir: String?
}

/// The parts of a call that say whether it is for this program at all.
struct Envelope: Decodable {
  struct Order: Decodable { let ability: String }
  let contract_version: String?
  let order: Order?
}

func fail(_ line: String) -> Never {
  FileHandle.standardError.write(Data((line + "\n").utf8))
  exit(1)
}

func show(_ answer: some Encodable) {
  let encoder = JSONEncoder()
  encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
  guard let printed = try? encoder.encode(answer) else { fail("The answer could not be written down.") }
  FileHandle.standardOutput.write(printed + Data("\n".utf8))
}

func serve<Tool: StudioTool>(_ tool: Tool, _ call: String) async {
  let card = await tool.card()
  switch call {
  case "card": return show(card)
  // Written out, because an encoder leaves an empty value away.
  case "check": return show(["why_not": await tool.obstacle()?.sentence] as [String: String?])
  // Every job has ended by the time that anyone knows its name.
  case "cancel": return show(["result": "too_late"])
  default: break
  }

  let sent = FileHandle.standardInput.readDataToEndOfFile()
  guard let envelope = try? JSONDecoder().decode(Envelope.self, from: sent),
    envelope.contract_version == nil || envelope.contract_version == "ToolCall@v1"
  else { fail("The request is not a ToolCall@v1.") }
  if let ability = envelope.order?.ability, ability != card.ability {
    let sentence = "\(card.name) cannot do this kind of work."
    if call == "plan" { return show(Plan<Tool.Settings>(why_not: sentence)) }
    fail(sentence)
  }
  guard let request = try? JSONDecoder().decode(ToolCall<Tool.Order, Tool.Settings>.self, from: sent) else {
    fail("The request has an order that \(card.name) cannot read.")
  }

  switch call {
  case "plan":
    guard let order = request.order else { fail("The request has no order.") }
    do {
      if let obstacle = await tool.obstacle() { throw obstacle }
      show(Plan(options: [try await tool.plan(order)]))
    } catch {
      let why = refusal(error)
      show(Plan<Tool.Settings>(why_not: why.sentence, ask_again: why.again != .never))
    }

  case "start":
    guard let order = request.order, let settings = request.option?.settings, let key = request.key else {
      fail("A job needs an order, an option and a key.")
    }
    let folder = folder(request.out_dir)
    let job_id = "\(card.tool_id)-\(fingerprint(key))"
    if let done: Job<Tool.Answer> = finished(job_id, in: folder) { return show(done) }
    do {
      if let obstacle = await tool.obstacle() { throw obstacle }
      let made = try await tool.make(order, settings, in: folder, as: job_id)
      let job = Job(job_id: job_id, state: "done", files: made.files, words: made.words, answer: made.answer)
      // Last, so that a job that is written down has all its files.
      try save(JSONEncoder().encode(job), to: record(job_id, in: folder))
      show(job)
    } catch {
      let why = refusal(error)
      show(Job<Tool.Answer>(job_id: job_id, state: "failed", reason: why.sentence, again: why.again.rawValue))
    }

  case "look":
    guard let job_id = request.job_id else { fail("The request names no job.") }
    show(
      finished(job_id, in: folder(request.out_dir))
        ?? Job<Tool.Answer>(
          job_id: job_id, state: "failed", reason: "This job was not finished. Making it again costs nothing.",
          again: "now"))

  default: fail("The calls are card, check, plan, start, look and cancel.")
  }
}

func folder(_ path: String?) -> URL {
  var isFolder: ObjCBool = false
  guard let path, FileManager.default.fileExists(atPath: path, isDirectory: &isFolder), isFolder.boolValue else {
    fail("The studio's folder for this job is not there.")
  }
  return URL(fileURLWithPath: path, isDirectory: true)
}

/// Where a finished job is written down. Its name is a fingerprint, since an id from outside could be a path.
func record(_ job_id: String, in folder: URL) -> URL {
  folder.appending(path: "\(fingerprint(job_id)).job.json")
}

func finished<Answer>(_ job_id: String, in folder: URL) -> Job<Answer>? {
  guard let written = try? Data(contentsOf: record(job_id, in: folder)),
    let job = try? JSONDecoder().decode(Job<Answer>.self, from: written),
    job.files.allSatisfy({ FileManager.default.fileExists(atPath: $0.path) })
  else { return nil }
  return job
}

func refusal(_ error: any Error) -> Refusal {
  if let refusal = error as? Refusal { return refusal }
  note(error)
  return Refusal("Something on this Mac failed in a way that was not expected.", again: .later)
}

/// Leave a trace of a failure that no sentence tells about: its kind only, since its text can hold what was given.
func note(_ error: any Error) {
  FileHandle.standardError.write(Data("\(type(of: error)) \((error as NSError).code)\n".utf8))
}

let arguments = CommandLine.arguments
let name = URL(fileURLWithPath: arguments[0]).lastPathComponent
guard arguments.count == 2 else { fail("usage: \(name) card|check|plan|start|look|cancel") }
switch name {
case "mac-voice": await serve(Voice(), arguments[1])
case "mac-eye": await serve(Eye(), arguments[1])
case "mac-ear": await serve(Ear(), arguments[1])
case "mac-writer": await serve(Writer(), arguments[1])
case "mac-titles": await serve(Titles(), arguments[1])
default: fail("Call it as mac-voice, mac-eye, mac-ear, mac-writer or mac-titles.")
}
