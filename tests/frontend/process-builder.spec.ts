// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SessionWizard from '../../frontend/src/components/SessionWizard.vue'
import { mountWithI18n } from './support/mount'

const createProcess = vi.fn()
const createAssembly = vi.fn()
const getProviders = vi.fn()

vi.mock('../../frontend/src/api', () => ({
	api: {
		createProcess: (...args: unknown[]) => createProcess(...args),
		createAssembly: (...args: unknown[]) => createAssembly(...args),
		getProviders: (...args: unknown[]) => getProviders(...args),
	},
	ApiError: class extends Error { status = 0 },
	BASE: '',
}))

beforeEach(() => {
	createProcess.mockReset().mockResolvedValue({
		assembly: { id: 'process-1', kind: 'process' },
		process: { assembly_id: 'process-1', revision: 1, steps: [] },
	})
	createAssembly.mockReset()
	getProviders.mockReset().mockResolvedValue({ polis: { url: 'https://polis.example', configured: true, key_hint: 'x' } })
})

async function mountProcess() {
	const wrapper = mountWithI18n(SessionWizard)
	await flushPromises()
	return wrapper
}
async function expand(wrapper: Awaited<ReturnType<typeof mountProcess>>, index: number) {
	await wrapper.findAll('.cz-process-step__toggle')[index].trigger('click')
}

describe('the assembly agenda and optional opinion polls', () => {
	it('keeps the Citizens-only template standalone and hides Polis templates without configuration', async () => {
		getProviders.mockResolvedValue({ polis: { url: '', configured: false, key_hint: '' } })
		const wrapper = await mountProcess()
		expect(wrapper.find('[data-test="process-add-polis"]').exists()).toBe(false)
		expect(wrapper.findAll('#cz-process-template option')).toHaveLength(1)
	})

	it('uses a process draft only when the agenda contains a poll', async () => {
		const wrapper = await mountProcess()
		await wrapper.find('#cz-process-name').setValue('Mobility process')
		await wrapper.find('#cz-process-template').setValue('polis-citizens-polis')
		expect(wrapper.findAll('.cz-process-step')).toHaveLength(3)
		await expand(wrapper, 1)
		await wrapper.find('.cz-advanced-options summary').trigger('click')
		await wrapper.find('[data-test="process-table-mode"]').setValue('mixed')
		await wrapper.find('[data-test="process-save"]').trigger('click')
		await flushPromises()

		expect(createAssembly).not.toHaveBeenCalled()
		const payload = createProcess.mock.calls[0][0]
		expect(payload.assembly).toMatchObject({
			name: 'Mobility process', default_table_count: 1, rounds: [], participant_consent: 'required',
		})
		expect(payload.steps.map((step: { type: string }) => step.type)).toEqual([
			'POLIS_POLL', 'CITIZENS_SESSION', 'POLIS_POLL',
		])
		expect(payload.steps[1].configuration.table_mode).toBe('mixed')
		expect(wrapper.emitted('created')?.[0]).toEqual(['process-1', []])
	})

	it('supports new and existing Polis conversations without publishing during creation', async () => {
		const wrapper = await mountProcess()
		await wrapper.find('#cz-process-name').setValue('Manual poll')
		await wrapper.find('[data-test="process-step-0"] textarea[id*="question"]').setValue('What should we decide?')
		await wrapper.find('[data-test="process-add-polis"]').trigger('click')
		await wrapper.find('input[value="attach"]').setValue()
		await wrapper.find('input[id*="conversation"]').setValue('conversation-7')
		await wrapper.find('[data-test="process-save"]').trigger('click')
		await flushPromises()
		expect(createProcess.mock.calls[0][0].steps[1].configuration).toEqual({ action: 'attach', conversation_id: 'conversation-7' })
		expect(wrapper.text()).toContain('No public poll, recording or QR code is created')
	})

	it('reorders with accessible buttons and announces the new position', async () => {
		const wrapper = await mountProcess()
		await wrapper.find('[data-test="process-add-citizens"]').trigger('click')
		const titles = () => wrapper.findAll('.cz-process-step__toggle strong').map((row) => row.text())
		await wrapper.findAll('[data-test="process-move-up"]')[1].trigger('click')
		expect(titles()[0]).toContain('Table discussion')
		expect(wrapper.find('[aria-live="polite"]').text()).toContain('position 1')
		expect(wrapper.findAll('[data-test="process-move-up"]')[0].attributes('disabled')).toBeDefined()
		expect(wrapper.findAll('[data-test="process-move-down"]')[1].attributes('disabled')).toBeDefined()
	})

	it('supports native drag and drop as an alternative to the buttons', async () => {
		const wrapper = await mountProcess()
		await wrapper.find('[data-test="process-add-polis"]').trigger('click')
		const rows = wrapper.findAll('.cz-process-step')
		const dataTransfer = { setData: vi.fn(), effectAllowed: '' }
		await rows[1].trigger('dragstart', { dataTransfer })
		await rows[0].trigger('drop')
		expect(wrapper.findAll('.cz-process-step__toggle strong')[0].text()).toContain('Opinion poll')
	})

	it('adds, expands and removes either supported step type', async () => {
		const wrapper = await mountProcess()
		expect(wrapper.find('[data-test="process-save"]').attributes('disabled')).toBeDefined()
		await wrapper.find('[data-test="process-add-polis"]').trigger('click')
		expect(wrapper.findAll('.cz-process-step')).toHaveLength(2)
		expect(wrapper.find('[data-test="process-step-1"] input[id*="step-title"]').exists()).toBe(true)
		await wrapper.findAll('[data-test="process-remove-step"]')[1].trigger('click')
		expect(wrapper.findAll('.cz-process-step')).toHaveLength(1)
		expect(wrapper.find('[data-test="process-step-0"] textarea[id*="question"]').exists()).toBe(true)
	})
})
