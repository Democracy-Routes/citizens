// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { readFile, writeFile } from 'node:fs/promises'
import { expect, it, vi } from 'vitest'
import type { StoredChunk, StoredRecording } from '../../frontend/src/recorder/idb'

vi.mock('../../frontend/src/recorder/logger', () => ({ clientLog: vi.fn(), ship: vi.fn() }))
vi.mock('../../frontend/src/recorder/idb', () => ({
	idb: { chunksFor: vi.fn(), getRecordings: vi.fn() },
}))
const { RecorderEngine } = await import('../../frontend/src/recorder/engine')
const { idb } = await import('../../frontend/src/recorder/idb')

it('exports every original container in a checksummed recovery archive', async () => {
	const a = process.env.DR_AUDIT_MEDIA_A ? await readFile(process.env.DR_AUDIT_MEDIA_A) : Buffer.from('first')
	const b = process.env.DR_AUDIT_MEDIA_B ? await readFile(process.env.DR_AUDIT_MEDIA_B) : Buffer.from('second')
	const chunks = [a, b].map((bytes, seq): StoredChunk => ({
		key: `audit-rec:${seq}`, recordingId: 'audit-rec', seq, segment: seq,
		blob: new Blob([bytes], { type: 'audio/mp4' }), sha256: '', sizeBytes: bytes.length,
		createdAt: seq, acked: false, attempts: 0,
	}))
	const recording: StoredRecording = {
		recordingId: 'audit-rec', assemblyId: 'audit-assembly', roundId: 'round',
		tableNumber: 1, mimeType: 'audio/mp4', startedAt: 1, finishedAt: 2,
		totalChunks: 2, serverComplete: false, captureIncomplete: false, captureInterrupted: true,
	}
	vi.mocked(idb.chunksFor).mockResolvedValue(chunks)
	vi.mocked(idb.getRecordings).mockResolvedValue([recording])
	const engine = new RecorderEngine()
	engine.state.recordingId = 'audit-rec'

	const archive = await engine.localAudioArchive()
	const bytes = Buffer.from(await archive.blob.arrayBuffer())
	if (process.env.DR_AUDIT_MEDIA_OUT) await writeFile(process.env.DR_AUDIT_MEDIA_OUT, bytes)

	expect(archive.filename).toBe('citizens-audit-rec-recovery.zip')
	expect(bytes.subarray(0, 4).toString('hex')).toBe('504b0304')
	expect(bytes.includes(a)).toBe(true)
	expect(bytes.includes(b)).toBe(true)
	expect(bytes.includes(Buffer.from('"complete": false'))).toBe(true)
	expect(bytes.includes(Buffer.from('"capture_interrupted": true'))).toBe(true)
})
