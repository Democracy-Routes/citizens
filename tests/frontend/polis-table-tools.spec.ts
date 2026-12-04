// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import PolisTableTools from '../../frontend/src/components/PolisTableTools.vue'
import { mountWithI18n } from './support/mount'

const listLinks = vi.fn()
const issueLink = vi.fn()
const revokeLink = vi.fn()
const refreshLinks = vi.fn()
const previewTables = vi.fn()
const applyPlan = vi.fn()

vi.mock('../../frontend/src/api', () => ({
	api: {
		listPolisParticipantLinks: (...a: unknown[]) => listLinks(...a),
		issuePolisParticipantLink: (...a: unknown[]) => issueLink(...a),
		revokePolisParticipantLink: (...a: unknown[]) => revokeLink(...a),
		refreshPolisParticipantLinks: (...a: unknown[]) => refreshLinks(...a),
		previewPolisTables: (...a: unknown[]) => previewTables(...a),
		applyPolisTablePlan: (...a: unknown[]) => applyPlan(...a),
	},
}))
vi.mock('../../frontend/src/components/ui/toast', () => ({ toast: vi.fn() }))

const cycle = {
	id: 'cycle-1', conversation_id: 'abc', origin: 'CITIZENS' as const, direction: 'BIDIRECTIONAL' as const,
	status: 'ACTIVE' as const, url: 'https://p.example/abc', moderation_url: null, report_url: null,
	round_id: null, result_snapshot_id: null, pushed_at: null, results_fetched_at: null, closed_at: null,
	created_at: '2026-12-03T10:00:00Z', latest_status: 'ready' as const, latest_math_tick: 8,
}
const assembly = {
	id: 'a1', kind: 'assembly' as const, name: 'Bologna',
	rounds: [{ id: 'round-1', position: 1, title: 'Next session', status: 'NOT_STARTED' }],
}
const rows = [
	{ participant_id: 'p1', label: 'P001', name: 'One', link: null },
	{ participant_id: 'p2', label: 'P002', name: 'Two', link: {
		state: 'ISSUED', consent_method: 'ORGANIZER', consent_at: '2026-12-03T10:00:00Z',
		expires_at: '2027-01-02T10:00:00Z', revoked_at: null, mapping_state: 'UNGROUPED',
		group_id: null, mapped_at: '2026-12-03T10:00:00Z', math_tick: 8,
	} },
]
const plan = {
	id: 'plan-1', cycle_id: 'cycle-1', round_id: 'round-1', status: 'PREVIEW',
	created_at: '2026-12-03T10:00:00Z', applied_at: null, applied_by: null,
	preview: {
		mode: 'mixed', seed: 'cycle-1:round-1', table_size: 5, table_count: 1,
		assignments: [{ participant_id: 'p1', table_number: 1 }],
		tables: [{ number: 1, participant_ids: ['p1'], size: 1, capacity: 5, clusters: {}, ungrouped_count: 1 }],
		ungrouped: ['p1'], unassigned: [],
		warnings: [{ code: 'ungrouped_participants', message: 'internal English' }],
	},
}

beforeEach(() => {
	listLinks.mockReset().mockResolvedValue({ cycle_id: 'cycle-1', participants: rows })
	issueLink.mockReset().mockResolvedValue({ url: 'https://p.example/abc?xid=random', created: true })
	revokeLink.mockReset().mockResolvedValue(undefined)
	refreshLinks.mockReset().mockResolvedValue({ queued: true })
	previewTables.mockReset().mockResolvedValue({ ...plan, created: true })
	applyPlan.mockReset().mockResolvedValue({ ...plan, status: 'APPLIED' })
})

describe('optional Polis participant and table tools', () => {
	it('gates links on consent and supports refresh, both modes, and confirmed apply/revoke', async () => {
		const wrapper = mountWithI18n(PolisTableTools, { props: { assembly, cycle } })
		await flushPromises()
		expect(wrapper.find('[data-test="polis-issue-p1"]').attributes('disabled')).toBeDefined()
		await wrapper.find('[data-test="polis-consent-p1"]').setValue(true)
		await wrapper.find('[data-test="polis-issue-p1"]').trigger('click')
		await flushPromises()
		expect(issueLink).toHaveBeenCalledWith('a1', 'cycle-1', 'p1', true)
		expect(wrapper.text()).toContain('https://p.example/abc?xid=random')
		expect(wrapper.text()).toContain('Ungrouped')

		await wrapper.find('[data-test="polis-mapping-refresh"]').trigger('click')
		expect(refreshLinks).toHaveBeenCalledWith('a1', 'cycle-1')
		await wrapper.find('[data-test="polis-table-preview"]').trigger('click')
		await flushPromises()
		expect(previewTables).toHaveBeenLastCalledWith('a1', 'cycle-1', {
			round_id: 'round-1', mode: 'mixed', table_size: 5,
		})
		expect(wrapper.find('[data-test="polis-table-plan"]').text()).toContain('Participants without a group')
		await wrapper.find('[data-test="polis-table-mode"]').setValue('homogeneous')
		await wrapper.find('[data-test="polis-table-preview"]').trigger('click')
		await flushPromises()
		expect(previewTables).toHaveBeenLastCalledWith('a1', 'cycle-1', {
			round_id: 'round-1', mode: 'homogeneous', table_size: 5,
		})

		await wrapper.find('[data-test="polis-table-apply"]').trigger('click')
		expect(applyPlan).not.toHaveBeenCalled()
		const applyConfirm = wrapper.findAll('button').filter((button) => button.text() === 'Apply this preview')
		await applyConfirm[applyConfirm.length - 1].trigger('click')
		await flushPromises()
		expect(applyPlan).toHaveBeenCalledWith('a1', 'plan-1')

		await wrapper.find('[data-test="polis-revoke-p2"]').trigger('click')
		expect(revokeLink).not.toHaveBeenCalled()
		const revokeConfirm = wrapper.findAll('button').filter((button) => button.text() === 'Revoke link')
		await revokeConfirm[revokeConfirm.length - 1].trigger('click')
		await flushPromises()
		expect(revokeLink).toHaveBeenCalledWith('a1', 'cycle-1', 'p2')
		wrapper.unmount()
	})
})
