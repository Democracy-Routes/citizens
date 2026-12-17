// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { StoredChunk, StoredRecording } from '../../frontend/src/recorder/idb'

const complete = vi.fn(() => new Promise(() => undefined))
vi.mock('../../frontend/src/recorder/api', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('../../frontend/src/recorder/api')
  return { ...actual, recorderApi: {
    start: vi.fn().mockResolvedValue({ recording_id: 'audit-rec' }),
    heartbeat: vi.fn().mockResolvedValue({ ok: true }),
    complete,
    recordingStatus: vi.fn(),
  } }
})
vi.mock('../../frontend/src/recorder/logger', () => ({ clientLog: vi.fn(), ship: vi.fn() }))
vi.mock('../../frontend/src/recorder/transfer', () => ({ transferChunk: vi.fn().mockResolvedValue(undefined) }))
vi.mock('../../frontend/src/recorder/useWakeLock', () => ({ wakeLockHeld: { value: true } }))
vi.mock('../../frontend/src/recorder/idb', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('../../frontend/src/recorder/idb')
  return { ...actual, idb: {
    getRecordings: vi.fn(), putRecording: vi.fn(), chunksFor: vi.fn(), putChunk: vi.fn(),
    countFor: vi.fn().mockResolvedValue(0), deleteChunksFor: vi.fn(), deleteRecording: vi.fn(),
  } }
})

const { RecorderEngine } = await import('../../frontend/src/recorder/engine')
const { idb } = await import('../../frontend/src/recorder/idb')

type FakeRecorder = {
  state: string
  ondataavailable: ((event: { data: Blob }) => void) | null
  onstop: (() => void) | null
  onerror: unknown
  start: ReturnType<typeof vi.fn>
  stop: ReturnType<typeof vi.fn>
  requestData: ReturnType<typeof vi.fn>
}
let recorders: FakeRecorder[] = []
let recordings: StoredRecording[] = []
let chunks: StoredChunk[] = []
let readError = false

function metadata(overrides: Partial<StoredRecording> = {}): StoredRecording {
  return { recordingId: 'audit-rec', assemblyId: 'audit-assembly', roundId: 'round', tableNumber: 1,
    mimeType: 'audio/webm', startedAt: 1, finishedAt: null, totalChunks: null,
    serverComplete: false, ...overrides }
}
async function textInventory() { return Promise.all(chunks.sort((a, b) => a.seq - b.seq).map(c => c.blob.text())) }
function internal(engine: InstanceType<typeof RecorderEngine>) {
  return engine as unknown as {
    chunkPipeline: Promise<void>
    interruptCapture(cause: 'track_ended'): Promise<void>
    unsavedChunks: Map<number, Blob>
    enqueueChunk(blob: Blob, segment?: number): void
  }
}

beforeEach(() => {
  recorders = []
  recordings = [metadata()]
  chunks = []
  readError = false
  complete.mockClear()
  vi.mocked(idb.getRecordings).mockImplementation(async () => recordings)
  vi.mocked(idb.putRecording).mockImplementation(async record => {
    const index = recordings.findIndex(r => r.recordingId === record.recordingId)
    if (index >= 0) recordings[index] = { ...record }
    else recordings.push({ ...record })
    return record.recordingId
  })
  vi.mocked(idb.chunksFor).mockImplementation(async () => {
    if (readError) throw new Error('IndexedDB unavailable')
    return [...chunks]
  })
  vi.mocked(idb.putChunk).mockImplementation(async chunk => {
    const index = chunks.findIndex(c => c.key === chunk.key)
    if (index >= 0) chunks[index] = { ...chunk }
    else chunks.push({ ...chunk })
    return chunk.key
  })
  vi.mocked(idb.deleteChunksFor).mockImplementation(async id => { chunks = chunks.filter(c => c.recordingId !== id) })
  vi.mocked(idb.deleteRecording).mockImplementation(async id => { recordings = recordings.filter(r => r.recordingId !== id) })
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: {
    getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [], getAudioTracks: () => [] }),
  } })
  class ControlledRecorder {
    static isTypeSupported = () => true
    state = 'recording'
    ondataavailable: ((event: { data: Blob }) => void) | null = null
    onstop: (() => void) | null = null
    onerror: unknown = null
    start = vi.fn()
    stop = vi.fn()
    requestData = vi.fn()
    constructor() { recorders.push(this as FakeRecorder) }
  }
  vi.stubGlobal('MediaRecorder', ControlledRecorder)
})
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

describe('recording completion safety', () => {
  it('AUDIT-REC-001 retains a final blob delivered after Finish during microphone interruption', async () => {
    const engine = new RecorderEngine()
    await engine.start('token', 'round', 'audit-assembly', 1)
    recorders[0].ondataavailable?.({ data: new Blob(['A']) })
    await internal(engine).chunkPipeline
    const interruption = internal(engine).interruptCapture('track_ended')
    const finishing = engine.finish()
    recorders[0].ondataavailable?.({ data: new Blob(['B']) })
    recorders[0].onstop?.()
    await Promise.all([interruption, finishing])
    await internal(engine).chunkPipeline
    expect(await textInventory()).toEqual(['A', 'B'])
  })

  it('AUDIT-REC-002 recovery retains every late blob without certifying a timed-out capture', async () => {
    vi.useFakeTimers()
    const engine = new RecorderEngine()
    await engine.start('token', 'round', 'audit-assembly', 1)
    recorders[0].ondataavailable?.({ data: new Blob(['A']) })
    await internal(engine).chunkPipeline
    const finishing = engine.finish()
    await vi.advanceTimersByTimeAsync(5_100)
    await finishing
    recorders[0].ondataavailable?.({ data: new Blob(['B']) })
    await internal(engine).chunkPipeline
    expect(await textInventory()).toEqual(['A', 'B'])
    const recovered = new RecorderEngine()
    expect(recordings[0]).toMatchObject({ totalChunks: 2, captureIncomplete: true })
    await recovered.resumeSync('token', recordings[0])
    await vi.advanceTimersByTimeAsync(0)
    expect(complete).not.toHaveBeenCalled()
  })

  it('AUDIT-REC-003 does not certify an unsealed crashed prefix', async () => {
    recordings = [metadata()]
    chunks = [{ key: 'audit-rec:0', recordingId: 'audit-rec', seq: 0, blob: new Blob(['A']),
      sha256: 'a', sizeBytes: 1, createdAt: 1, acked: true, attempts: 1 }]
    const recovered = new RecorderEngine()
    await recovered.resumeSync('token', recordings[0])
    await flushPromises()
    expect(complete).not.toHaveBeenCalled()
  })

})
