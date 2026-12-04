// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SessionWizard from '../../frontend/src/components/SessionWizard.vue'
import { mountWithI18n } from './support/mount'

const createProcess = vi.fn()
const createSession = vi.fn()
const createAssembly = vi.fn()

vi.mock('../../frontend/src/api', () => ({
	api: {
		createProcess: (...args: unknown[]) => createProcess(...args),
		createSession: (...args: unknown[]) => createSession(...args),
		createAssembly: (...args: unknown[]) => createAssembly(...args),
	},
	ApiError: class extends Error { status = 0 },
	BASE: '',
}))

beforeEach(() => {
	createProcess.mockReset().mockResolvedValue({
		assembly: { id: 'process-1', kind: 'process' },
		process: { assembly_id: 'process-1', revision: 1, steps: [] },
	})
	createSession.mockReset()
	createAssembly.mockReset()
})

async function mountProcess() {
	const wrapper = mountWithI18n(SessionWizard)
	await wrapper.find('[data-test="wizard-process-choice"]').setValue()
	return wrapper
}

describe('the linear process builder', () => {
	it('keeps the existing wizard as the default and opens the builder by choice', async () => {
		const wrapper = mountWithI18n(SessionWizard)
		expect(wrapper.find('#cz-session-question').exists()).toBe(true)
		expect(wrapper.find('[data-test="process-builder"]').exists()).toBe(false)
		await wrapper.find('[data-test="wizard-process-choice"]').setValue()
		expect(wrapper.find('[data-test="process-builder"]').exists()).toBe(true)
		expect(wrapper.find('#cz-session-question').exists()).toBe(false)
	})

	it('selects a template, edits steps and saves a draft without invites', async () => {
		const wrapper = await mountProcess()
		await wrapper.find('#cz-process-name').setValue('Mobility process')
		await wrapper.find('#cz-process-template').setValue('polis-citizens-polis')
		expect(wrapper.findAll('.cz-process-step')).toHaveLength(3)
		await wrapper.find('[data-test="process-table-mode"]').setValue('mixed')
		await wrapper.find('[data-test="process-save"]').trigger('click')
		await flushPromises()

		const payload = createProcess.mock.calls[0][0]
		expect(payload.assembly).toMatchObject({
			name: 'Mobility process', default_table_count: 5, rounds: [], participant_consent: 'required',
		})
		expect(payload.steps.map((step: { type: string }) => step.type)).toEqual([
			'POLIS_POLL', 'CITIZENS_SESSION', 'POLIS_POLL',
		])
		expect(payload.steps[1].configuration.table_mode).toBe('mixed')
		expect(wrapper.emitted('created')?.[0]).toEqual(['process-1', []])
	})

	it('reorders with accessible buttons and announces the new position', async () => {
		const wrapper = await mountProcess()
		const titles = () => wrapper.findAll('.cz-process-step__head strong').map((row) => row.text())
		expect(titles()[0]).toContain('Polis poll')
		await wrapper.findAll('[data-test="process-move-down"]')[0].trigger('click')
		expect(titles()[0]).toContain('Citizens discussion')
		expect(wrapper.find('[aria-live="polite"]').text()).toContain('position 2')
		expect(wrapper.findAll('[data-test="process-move-up"]')[0].attributes('disabled')).toBeDefined()
		expect(wrapper.findAll('[data-test="process-move-down"]')[1].attributes('disabled')).toBeDefined()
	})

	it('supports native drag and drop as an alternative to the buttons', async () => {
		const wrapper = await mountProcess()
		const rows = wrapper.findAll('.cz-process-step')
		const dataTransfer = { setData: vi.fn(), effectAllowed: '' }
		await rows[0].trigger('dragstart', { dataTransfer })
		await rows[1].trigger('drop')
		expect(wrapper.findAll('.cz-process-step__head strong')[0].text()).toContain('Citizens discussion')
	})

	it('adds and removes either step type and requires a process name', async () => {
		const wrapper = await mountProcess()
		expect(wrapper.find('[data-test="process-save"]').attributes('disabled')).toBeDefined()
		await wrapper.find('[data-test="process-add-polis"]').trigger('click')
		expect(wrapper.findAll('.cz-process-step')).toHaveLength(3)
		await wrapper.findAll('[data-test="process-remove-step"]')[2].trigger('click')
		expect(wrapper.findAll('.cz-process-step')).toHaveLength(2)
		await wrapper.find('#cz-process-name').setValue('Named')
		expect(wrapper.find('[data-test="process-save"]').attributes('disabled')).toBeUndefined()
	})
})
