// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ProcessTimeline from '../../frontend/src/components/ProcessTimeline.vue'
import { ApiError } from '../../frontend/src/api'
import type { ProcessDetail, ProcessStep } from '../../frontend/src/types'
import { mountWithI18n } from './support/mount'

const activate = vi.fn()
const complete = vi.fn()
const reorder = vi.fn()

vi.mock('../../frontend/src/api', () => ({
	ApiError: class extends Error {
		status: number
		constructor(status: number, message: string) { super(message); this.status = status }
	},
	api: {
		activateProcessStep: (...args: unknown[]) => activate(...args),
		completeProcessStep: (...args: unknown[]) => complete(...args),
		reorderProcessSteps: (...args: unknown[]) => reorder(...args),
	},
	BASE: '',
}))

function step(position: number, status: ProcessStep['status'], type: 'POLIS_POLL' | 'CITIZENS_SESSION' = 'POLIS_POLL'): ProcessStep {
	return {
		id: `s${position}`, position, status, type, title: `Step ${position}`,
		configuration: type === 'POLIS_POLL'
			? { action: 'new', conversation_id: '' }
			: { question: 'Q', objective: '', duration_minutes: 30, use_previous_results: true, table_mode: 'mixed', table_size: 5, table_count: null, seed: '' },
		round_id: null, cycle_id: null, activated_at: null, completed_at: null,
		created_at: 'now', updated_at: 'now', round: null, cycle: null, provenance: null,
	}
}
function process(): ProcessDetail {
	const first = step(1, 'COMPLETE')
	const second = step(2, 'ACTIVE', 'CITIZENS_SESSION')
	second.id = 'current'
	second.provenance = { source_step_id: 's1', source_snapshot_id: 'snapshot-1' }
	const third = step(3, 'PLANNED')
	return {
		assembly_id: 'p1', revision: 4, current_step_id: 'current',
		next_action: { type: 'complete_step', step_id: 'current' }, complete: false,
		steps: [first, second, third],
	}
}

beforeEach(() => {
	activate.mockReset()
	complete.mockReset()
	reorder.mockReset()
})

describe('the process execution timeline', () => {
	it('shows current state, frozen provenance and locked history', () => {
		const wrapper = mountWithI18n(ProcessTimeline, { props: { assemblyId: 'p1', process: process() } })
		expect(wrapper.find('h3').text()).toBe('Step 2')
		expect(wrapper.text()).toContain('snapshot-1')
		expect(wrapper.text()).toContain('History locked')
		expect(wrapper.findAll('[data-test="process-detail-move-up"]')[0].attributes('disabled')).toBeDefined()
		expect(wrapper.find('[data-test="process-next-action"]').text()).toContain('Mark this step complete')
	})

	it('describes a planned Polis to Citizens handoff before the cycle exists', () => {
		const draft = process()
		const poll = step(1, 'PLANNED')
		const discussion = step(2, 'PLANNED', 'CITIZENS_SESSION')
		discussion.provenance = { source_step_id: poll.id, source_cycle_id: null, source_snapshot_id: null }
		draft.steps = [poll, discussion]
		draft.current_step_id = poll.id
		draft.next_action = { type: 'activate_step', step_id: poll.id }
		const wrapper = mountWithI18n(ProcessTimeline, { props: { assemblyId: 'p1', process: draft } })
		expect(wrapper.text()).toContain('Receives the aggregate results')
		expect(wrapper.text()).not.toContain('Can use only statements reviewed')
	})

	it('confirms completion and emits the server revision', async () => {
		const updated = { ...process(), revision: 5 }
		complete.mockResolvedValue(updated)
		const wrapper = mountWithI18n(ProcessTimeline, { props: { assemblyId: 'p1', process: process() } })
		await wrapper.find('[data-test="process-next-action"]').trigger('click')
		expect(wrapper.find('[role="dialog"]').text()).toContain('immutable history')
		await wrapper.findAll('[role="dialog"] button').find((button) => button.text() === 'Complete step')!.trigger('click')
		await flushPromises()
		expect(complete).toHaveBeenCalledWith('p1', 'current', 4)
		expect(wrapper.emitted('updated')?.[0]).toEqual([updated])
	})

	it('reorders only future planned steps', async () => {
		const draft = process()
		draft.steps = [step(1, 'PLANNED'), step(2, 'PLANNED'), step(3, 'PLANNED')]
		draft.current_step_id = 's1'
		draft.next_action = { type: 'activate_step', step_id: 's1' }
		const updated = { ...draft, revision: 5 }
		reorder.mockResolvedValue(updated)
		const wrapper = mountWithI18n(ProcessTimeline, { props: { assemblyId: 'p1', process: draft } })
		await wrapper.findAll('[data-test="process-detail-move-down"]')[0].trigger('click')
		await flushPromises()
		expect(reorder).toHaveBeenCalledWith('p1', 4, ['s2', 's1', 's3'])
		expect(wrapper.emitted('updated')?.[0]).toEqual([updated])
	})

	it('reloads after a revision conflict instead of overwriting another tab', async () => {
		complete.mockRejectedValue(new ApiError(409, 'PROCESS_REVISION_CONFLICT'))
		const wrapper = mountWithI18n(ProcessTimeline, { props: { assemblyId: 'p1', process: process() } })
		await wrapper.find('[data-test="process-next-action"]').trigger('click')
		await wrapper.findAll('[role="dialog"] button').find((button) => button.text() === 'Complete step')!.trigger('click')
		await flushPromises()
		expect(wrapper.emitted('refresh')).toHaveLength(1)
		expect(wrapper.find('[role="alert"]').text()).toContain('another tab')
	})
})
