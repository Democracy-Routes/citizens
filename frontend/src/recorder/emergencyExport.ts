// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { audioExtension, type LocalAudio } from './saveAudio'
import { sha256Blob } from './sha'
import type { StoredChunk, StoredRecording } from './idb'

interface ArchiveEntry {
	name: string
	bytes: Uint8Array<ArrayBuffer>
	crc: number
}

let crcTable: Uint32Array | null = null

function crc32(bytes: Uint8Array): number {
	if (!crcTable) {
		crcTable = new Uint32Array(256)
		for (let n = 0; n < 256; n++) {
			let value = n
			for (let bit = 0; bit < 8; bit++) value = (value & 1) ? 0xedb88320 ^ (value >>> 1) : value >>> 1
			crcTable[n] = value >>> 0
		}
	}
	let crc = 0xffffffff
	for (const byte of bytes) crc = crcTable[(crc ^ byte) & 0xff] ^ (crc >>> 8)
	return (crc ^ 0xffffffff) >>> 0
}

function u16(value: number): Uint8Array<ArrayBuffer> {
	const bytes = new Uint8Array(2)
	new DataView(bytes.buffer).setUint16(0, value, true)
	return bytes
}

function u32(value: number): Uint8Array<ArrayBuffer> {
	const bytes = new Uint8Array(4)
	new DataView(bytes.buffer).setUint32(0, value >>> 0, true)
	return bytes
}

function zip(entries: ArchiveEntry[]): Blob {
	const local: BlobPart[] = []
	const central: BlobPart[] = []
	let offset = 0
	for (const entry of entries) {
		const name = new TextEncoder().encode(entry.name)
		const header = [
			u32(0x04034b50), u16(20), u16(0x0800), u16(0), u16(0), u16(0),
			u32(entry.crc), u32(entry.bytes.length), u32(entry.bytes.length), u16(name.length), u16(0),
		]
		local.push(...header, name, entry.bytes)
		central.push(
			u32(0x02014b50), u16(20), u16(20), u16(0x0800), u16(0), u16(0), u16(0),
			u32(entry.crc), u32(entry.bytes.length), u32(entry.bytes.length), u16(name.length),
			u16(0), u16(0), u16(0), u16(0), u32(0), u32(offset), name,
		)
		offset += 30 + name.length + entry.bytes.length
	}
	const centralSize = central.reduce((size, part) => size + (part instanceof Uint8Array ? part.length : 0), 0)
	return new Blob([
		...local,
		...central,
		u32(0x06054b50), u16(0), u16(0), u16(entries.length), u16(entries.length),
		u32(centralSize), u32(offset), u16(0),
	], { type: 'application/zip' })
}

export async function buildEmergencyArchive(
	chunks: StoredChunk[],
	unsaved: Map<number, Blob>,
	recording: StoredRecording,
	storageReadFailed = false,
): Promise<LocalAudio> {
	const pieces = new Map<number, { blob: Blob; stored?: StoredChunk }>()
	for (const chunk of chunks) pieces.set(chunk.seq, { blob: chunk.blob, stored: chunk })
	for (const [seq, blob] of unsaved) pieces.set(seq, { blob })
	const ordered = [...pieces.entries()].sort(([a], [b]) => a - b)
	const segments: Array<Record<string, unknown>> = []
	const entries: ArchiveEntry[] = []
	for (const [order, [sequence, piece]] of ordered.entries()) {
		const bytes = new Uint8Array(await piece.blob.arrayBuffer())
		const sha256 = piece.stored?.sha256 || await sha256Blob(piece.blob)
		const segment = piece.stored?.segment ?? 0
		const name = `segments/${String(order).padStart(6, '0')}-sequence-${sequence}-segment-${segment}.${audioExtension(piece.blob.type || recording.mimeType)}`
		entries.push({ name, bytes, crc: crc32(bytes) })
		segments.push({
			order, sequence, segment, file: name, mime: piece.blob.type || recording.mimeType,
			sha256, size_bytes: bytes.length, acknowledged: piece.stored?.acked ?? false,
		})
	}
	const contiguous = ordered.every(([sequence], index) => sequence === index)
	const complete = !storageReadFailed && !recording.captureIncomplete && !recording.captureInterrupted
		&& recording.totalChunks !== null && recording.totalChunks === ordered.length && contiguous
	const manifest = {
		format: 'democracy-routes-emergency-recovery/v1',
		complete,
		completeness: complete ? 'all-declared-segments-present' : 'partial-or-unverified',
		storage_read_failed: storageReadFailed,
		recording: {
			id: recording.recordingId,
			assembly_id: recording.assemblyId ?? null,
			round_id: recording.roundId,
			table_number: recording.tableNumber,
			started_at: recording.startedAt,
			finished_at: recording.finishedAt,
			declared_chunks: recording.totalChunks,
			capture_incomplete: recording.captureIncomplete === true,
			capture_interrupted: recording.captureInterrupted === true,
		},
		segments,
	}
	const manifestBytes = new TextEncoder().encode(`${JSON.stringify(manifest, null, 2)}\n`)
	entries.unshift({ name: 'manifest.json', bytes: manifestBytes, crc: crc32(manifestBytes) })
	return { blob: zip(entries), filename: '', chunks: ordered.length }
}
