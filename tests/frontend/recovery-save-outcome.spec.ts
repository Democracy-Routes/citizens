// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The recovery screen must say what happened to the audio it was asked to
 * save — not "Download started" whatever the browser did.
 *
 * On the iPhone at the 24 September 2026 rehearsal the tap navigated the tab
 * away from the recorder, and the note underneath had already promised a
 * download. The save now goes through the share sheet where there is one and
 * reports its outcome; a dismissed sheet is not a saved file.
 */
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import RecoverySync from '../../frontend/src/recorder/components/RecoverySync.vue'
import { idb, type StoredRecording } from '../../frontend/src/recorder/idb'
import { mountWithI18n } from './support/mount'

const saveBlob = vi.fn()
vi.mock('../../frontend/src/download', () => ({
	saveBlob: (...a: unknown[]) => saveBlob(...a),
	canShareFiles: () => true,
}))

const clientLog = vi.fn()
vi.mock('../../frontend/src/recorder/logger', () => ({
	clientLog: (...a: unknown[]) => clientLog(...a),
	ship: vi.fn().mockResolvedValue(undefined),
}))

vi.mock('../../frontend/src/recorder/idb', () => ({
	idb: {
		chunksFor: vi.fn().mockResolvedValue([
			{ seq: 1, blob: new Blob(['b']) },
			{ seq: 0, blob: new Blob(['a']) },
		]),
		deleteChunksFor: vi.fn(),
		deleteRecording: vi.fn(),
	},
}))

vi.mock('../../frontend/src/recorder/engine', () => ({
	RecorderEngine: class {
		state = {
			phase: 'failed',
			errorKind: 'gone',
			localChunks: 2,
			ackedChunks: 0,
			recordingId: 'rec-1',
			startedAt: 1,
		}
		resumeSync = vi.fn().mockResolvedValue(undefined)
		stop = vi.fn()
	},
	pickMimeType: () => 'audio/webm',
}))

const RECORDING: StoredRecording = {
	recordingId: 'rec-1',
	assemblyId: 'a1',
	roundId: 'round-1',
	tableNumber: 3,
	mimeType: 'audio/mp4',
	startedAt: 1,
	finishedAt: null,
	totalChunks: null,
	serverComplete: false,
}

async function tapSave() {
	const wrapper = mountWithI18n(RecoverySync, { props: { session: null, recording: RECORDING } })
	await flushPromises()
	await wrapper.findAll('button').find((b) => /download audio/i.test(b.text()))!.trigger('click')
	await flushPromises()
	return wrapper
}

beforeEach(() => {
	saveBlob.mockReset()
	clientLog.mockReset()
	vi.mocked(idb.chunksFor).mockResolvedValue([
		{ seq: 1, blob: new Blob(['b']) },
		{ seq: 0, blob: new Blob(['a']) },
	] as never)
})

async function archiveEntries(blob: Blob): Promise<Map<string, Uint8Array>> {
	const bytes = new Uint8Array(await blob.arrayBuffer())
	const view = new DataView(bytes.buffer)
	const entries = new Map<string, Uint8Array>()
	let offset = 0
	while (view.getUint32(offset, true) === 0x04034b50) {
		const size = view.getUint32(offset + 18, true)
		const nameLength = view.getUint16(offset + 26, true)
		const extraLength = view.getUint16(offset + 28, true)
		const name = new TextDecoder().decode(bytes.slice(offset + 30, offset + 30 + nameLength))
		const start = offset + 30 + nameLength + extraLength
		entries.set(name, bytes.slice(start, start + size))
		offset = start + size
	}
	return entries
}

describe('saving recovered audio', () => {
	it('says the file was saved when the share sheet took it', async () => {
		saveBlob.mockResolvedValue('shared')

		const wrapper = await tapSave()

		expect(wrapper.text()).toContain('File saved')
		expect(wrapper.text()).not.toContain('Download started')
	})

	it('keeps the download wording where an anchor download happened', async () => {
		saveBlob.mockResolvedValue('downloaded')

		expect((await tapSave()).text()).toContain('Download started')
	})

	it('says nothing when the person dismissed the share sheet', async () => {
		saveBlob.mockResolvedValue('cancelled')

		const text = (await tapSave()).text()
		expect(text).not.toContain('File saved')
		expect(text).not.toContain('Download started')
	})

	it('says the phone could not save when the share sheet refused, and keeps the page', async () => {
		saveBlob.mockRejectedValue(new DOMException('No activation', 'NotAllowedError'))

		const wrapper = await tapSave()

		expect(wrapper.text()).toContain('could not save the file')
		expect(wrapper.text()).toContain('Keep this page open')
		expect(clientLog).toHaveBeenCalledWith('error', 'audio_save_failed', expect.objectContaining({ name: 'NotAllowedError' }))
	})

	it('hands the share sheet the original chunks in an ordered recovery archive', async () => {
		saveBlob.mockResolvedValue('shared')

		await tapSave()

		const [blob, filename] = saveBlob.mock.calls[0] as [Blob, string]
		expect(filename).toBe('citizens-table-3-rec-1-recovered.zip')
		expect(blob.type).toBe('application/zip')
		const entries = await archiveEntries(blob)
		const audio = [...entries.entries()].filter(([name]) => name.startsWith('segments/'))
		expect(audio.map(([, bytes]) => new TextDecoder().decode(bytes))).toEqual(['a', 'b'])
		const manifest = JSON.parse(new TextDecoder().decode(entries.get('manifest.json')))
		expect(manifest.complete).toBe(false)
		expect(manifest.segments.map((segment: { sequence: number }) => segment.sequence)).toEqual([0, 1])
		expect(clientLog).toHaveBeenCalledWith(
			'info',
			'audio_save_requested',
			expect.objectContaining({ chunks: 2, share: true }),
		)
	})

	it('includes audio committed after the recovery screen appeared', async () => {
		const chunks = [{ seq: 0, blob: new Blob(['A']) }]
		vi.mocked(idb.chunksFor).mockImplementation(async () => [...chunks] as never)
		saveBlob.mockResolvedValue('downloaded')
		const wrapper = mountWithI18n(RecoverySync, { props: { session: null, recording: RECORDING } })
		await flushPromises()
		chunks.push({ seq: 1, blob: new Blob(['B']) })

		await wrapper.findAll('button').find((button) => /download audio/i.test(button.text()))!.trigger('click')
		await flushPromises()

		const entries = await archiveEntries(saveBlob.mock.calls[0][0] as Blob)
		const audio = [...entries.entries()].filter(([name]) => name.startsWith('segments/'))
		expect(audio.map(([, bytes]) => new TextDecoder().decode(bytes))).toEqual(['A', 'B'])
	})
})
