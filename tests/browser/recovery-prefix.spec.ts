// SPDX-License-Identifier: AGPL-3.0-or-later
import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'
import { CHUNK_MS, newPhone, organizerApi, seed } from './support/phone'

function syntheticMicrophone() {
	let shared: { destination: MediaStreamAudioDestinationNode } | undefined
	navigator.mediaDevices.getUserMedia = async () => {
		if (!shared) {
			const context = new AudioContext()
			const processor = context.createScriptProcessor(4096, 0, 1)
			let frame = 0
			processor.onaudioprocess = (event) => {
				const channel = event.outputBuffer.getChannelData(0)
				for (let i = 0; i < channel.length; i++, frame++) {
					channel[i] = 0.1 * Math.sin(2 * Math.PI * 440 * frame / context.sampleRate)
				}
			}
			const destination = context.createMediaStreamDestination()
			processor.connect(destination)
			shared = { destination }
		}
		return shared.destination.stream.clone()
	}
}

async function metadata(page: Page) {
	return page.evaluate(() => new Promise<{
		recordingId: string
		totalChunks: number | null
		serverComplete: boolean
		verificationVersion?: number
		captureIncomplete?: boolean
		captureInterrupted?: boolean
	}[]>((resolve, reject) => {
		const open = indexedDB.open('citizens-recorder')
		open.onsuccess = () => {
			const request = open.result.transaction('recordings').objectStore('recordings').getAll()
			request.onsuccess = () => resolve(request.result.filter((r) => r.recordingId !== '__selftest__'))
			request.onerror = () => reject(request.error)
		}
		open.onerror = () => reject(open.error)
	}))
}

async function serverStatus(page: Page, recordingId: string) {
	return page.evaluate(async (id) => {
		const stored = JSON.parse(localStorage.getItem('citizens-recorder-session') ?? '{}')
		const response = await fetch(`/api/v1/public/recorder/recordings/${id}`, {
			headers: { Authorization: `Bearer ${stored.session_token}` },
		})
		return response.json()
	}, recordingId)
}

for (const interruption of ['reload', 'closure']) {
	test(`interrupted prefix synchronizes after ${interruption} without becoming a clean capture`, async ({ browser }) => {
		const fixture = seed()
		const phone = await newPhone(browser, fixture.token)
		await phone.context.addInitScript(syntheticMicrophone)
		await phone.record()
		await phone.page.waitForTimeout(CHUNK_MS * 4)
		const id = await phone.recordingId()
		expect(id).toBeTruthy()
		if (interruption === 'reload') {
			await phone.page.reload()
		} else {
			await phone.page.close({ runBeforeUnload: false })
			phone.page = await phone.context.newPage()
			await phone.page.goto(`/recorder.html?chunkms=${CHUNK_MS}`)
		}
		await expect(phone.page.getByText('Recovered recording fully synchronized', { exact: false })).toBeVisible({ timeout: 90000 })
		const status = await serverStatus(phone.page, id!)
		expect(status.state).toBe('AUDIO_READY')
		expect(status.received_chunks).toBe(status.total_chunks)
		const [recovered] = await metadata(phone.page)
		expect(recovered).toMatchObject({
			recordingId: id, totalChunks: status.total_chunks, serverComplete: true,
			verificationVersion: 1, captureIncomplete: false, captureInterrupted: true,
		})
		await phone.page.evaluate(() => new Promise<void>((resolve, reject) => {
			const open = indexedDB.open('citizens-recorder')
			open.onsuccess = () => {
				const transaction = open.result.transaction(['recordings', 'chunks'], 'readwrite')
				transaction.objectStore('recordings').clear()
				transaction.objectStore('chunks').clear()
				transaction.oncomplete = () => resolve()
				transaction.onerror = () => reject(transaction.error)
			}
			open.onerror = () => reject(open.error)
		}))
		const files = organizerApi<{ rounds: { tables: { recording_id: string; closed_by: string | null }[] }[] }>(
			'GET', `/api/v1/assemblies/${fixture.assembly_id}/files`,
		)
		expect(files.status).toBe(200)
		const entry = files.body.rounds.flatMap((round) => round.tables).find((row) => row.recording_id === id)
		expect(entry?.closed_by).toBe('interrupted')
		await phone.context.close()
	})
}

test('interrupted prefix is never completed across a missing chunk', async ({ browser }) => {
	const fixture = seed()
	const phone = await newPhone(browser, fixture.token)
	await phone.context.addInitScript(syntheticMicrophone)
	await phone.record()
	await expect.poll(() => phone.localChunks(), { timeout: 20000 }).toBeGreaterThanOrEqual(3)
	const id = await phone.recordingId()
	expect(id).toBeTruthy()
	await phone.page.evaluate((recordingId) => new Promise<void>((resolve, reject) => {
		const open = indexedDB.open('citizens-recorder')
		open.onsuccess = () => {
			const request = open.result.transaction('chunks', 'readwrite').objectStore('chunks').delete(`${recordingId}:1`)
			request.onsuccess = () => resolve()
			request.onerror = () => reject(request.error)
		}
		open.onerror = () => reject(open.error)
	}), id)
	await phone.page.reload()
	await expect(phone.page.getByText('Audio chunks are missing', { exact: false })).toBeVisible({ timeout: 20000 })
	const [recovered] = await metadata(phone.page)
	expect(recovered).toMatchObject({ totalChunks: null, serverComplete: false, captureIncomplete: true, captureInterrupted: true })
	const status = await serverStatus(phone.page, id!)
	expect(status.state).toBe('RECORDING')
	expect(status.audio_available).toBe(false)
	const downloadPromise = phone.page.waitForEvent('download')
	await phone.page.getByRole('button', { name: 'Download audio file' }).click()
	const archive = await downloadPromise
	const bytes = await readFile((await archive.path())!)
	expect(bytes.includes(Buffer.from('sequence-0-segment-0'))).toBe(true)
	expect(bytes.includes(Buffer.from('sequence-2-segment-0'))).toBe(true)
	expect(bytes.includes(Buffer.from('"complete": false'))).toBe(true)
	await phone.context.close()
})
