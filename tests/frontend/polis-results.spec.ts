// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ReportTab from '../../frontend/src/components/ReportTab.vue'
import { mountWithI18n } from './support/mount'

const assemblyReport = vi.fn()
const assemblyProgress = vi.fn()
const refreshPolisResults = vi.fn()
const refreshFinalReport = vi.fn()

vi.mock('../../frontend/src/api', () => ({
	api: {
		assemblyReport: (...a: unknown[]) => assemblyReport(...a),
		assemblyProgress: (...a: unknown[]) => assemblyProgress(...a),
		refreshPolisResults: (...a: unknown[]) => refreshPolisResults(...a),
		refreshFinalReport: (...a: unknown[]) => refreshFinalReport(...a),
		closeSession: vi.fn(), reopenSession: vi.fn(), publishReport: vi.fn(), unpublishReport: vi.fn(),
		generateSynthesis: vi.fn(),
	},
	BASE: '',
}))
vi.mock('../../frontend/src/components/ui/toast', () => ({ toast: vi.fn() }))

const result = {
	schema: 'citizens.polis-results/1' as const,
	conversation: { id: 'abc', topic: 'Bologna' }, generated_at: '2026-12-03T10:00:00Z',
	calculation: { status: 'ready' as const, math_tick: 12 },
	participation: { participants: 12, voters: 9, voters_in_analysis: 3 },
	votes: { total: 20, agree: 12, disagree: 5, pass: 3 },
	statements: [{ tid: 3, text: 'More cycle lanes.', agree: 8, disagree: 1, pass: 1, group_informed_consensus: 0.82 }],
	groups: [{ id: 0, size: 3, statements: [{ tid: 3, agree: 2, disagree: 0, pass: 0, representative: {
		direction: 'agree' as const, n_success: 2, n_trials: 3, p_success: 0.8,
		p_test: 0.01, repness: 0.7, repness_test: 0.8, best_agree: true,
	} }] }],
	consensus: {
		agree: [{ tid: 3, text: 'More cycle lanes.', n_success: 8, n_trials: 10, p_success: 0.8, p_test: 0.01 }],
		disagree: [],
	},
}

const REPORT = {
	assembly: { name: 'Bologna', description: '', language: 'en', status: 'COMPLETE', participants: 4, expected_participants: 4, tables: 1 },
	method: '', methodology_note: '', include_drafts: false, published_at: null,
	closed_at: '2026-12-03T09:00:00Z', is_final: true,
	progress: { tables_expected: 1, tables_complete: 1, tables_contributed: 1, tables_missing: [], rounds_total: 1, rounds_analyzed: 1, complete: true },
	rounds: [],
	polis_results: {
		selected_snapshot_id: 'snap-new', latest_status: 'ready' as const, refresh_job: null, result,
		available_snapshots: [
			{ id: 'snap-new', status: 'ready' as const, math_tick: 13, generated_at: result.generated_at, fetched_at: '2026-12-03T11:00:00Z' },
			{ id: 'snap-old', status: 'ready' as const, math_tick: 12, generated_at: result.generated_at, fetched_at: result.generated_at },
		],
	},
}

const ASSEMBLY = { id: 'a1', kind: 'assembly' as const, name: 'Bologna', rounds: [] }

beforeEach(() => {
	assemblyReport.mockReset().mockResolvedValue(REPORT)
	assemblyProgress.mockReset().mockResolvedValue({ ...REPORT.progress, failures: { synthesis: null, rounds: {} } })
	refreshPolisResults.mockReset().mockResolvedValue({ queued: true })
	refreshFinalReport.mockReset().mockResolvedValue({ final_report_at: '2026-12-03T12:00:00Z' })
})

describe('Polis results in the unified report', () => {
	it('shows detailed groups and uses the explicitly selected snapshot for refresh', async () => {
		const wrapper = mountWithI18n(ReportTab, { props: { assembly: ASSEMBLY } })
		await flushPromises()
		expect(wrapper.find('[data-test="polis-participation"]').text()).toContain('9 voters')
		expect(wrapper.find('[data-test="polis-group"]').text()).toContain('Representative agreement: More cycle lanes.')

		await wrapper.find('[data-test="polis-snapshot"]').setValue('snap-old')
		await flushPromises()
		expect(assemblyReport).toHaveBeenLastCalledWith('a1', false, 'snap-old')

		await wrapper.find('[data-test="report-refresh-final"]').trigger('click')
		await flushPromises()
		expect(refreshFinalReport).toHaveBeenCalledWith('a1', 'snap-old')

		await wrapper.find('[data-test="polis-refresh"]').trigger('click')
		await flushPromises()
		expect(refreshPolisResults).toHaveBeenCalledWith('a1')
		wrapper.unmount()
	})
})
