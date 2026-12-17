// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { recorderApi } from '../../frontend/src/recorder/api'

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
	vi.useRealTimers()
	vi.unstubAllGlobals()
})

it('aborts a stalled request and allows the next retry to proceed', async () => {
	const signals: AbortSignal[] = []
	vi.stubGlobal('fetch', vi.fn((_input, init?: RequestInit) => {
		if (init?.signal) signals.push(init.signal)
		if (signals.length === 1) return new Promise((_resolve, reject) => {
			init?.signal?.addEventListener('abort', () => reject(new DOMException('Timed out', 'TimeoutError')))
		})
		return Promise.resolve({ ok: true, json: async () => ({ rounds: [] }) } as Response)
	}))

	const stalled = recorderApi.status('token')
	const rejection = expect(stalled).rejects.toThrow()
	await vi.advanceTimersByTimeAsync(60_001)
	await rejection
	expect(signals[0].aborted).toBe(true)

	await expect(recorderApi.status('token')).resolves.toEqual({ rounds: [] })
	expect(fetch).toHaveBeenCalledTimes(2)
})
