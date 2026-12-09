// SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
// SPDX-License-Identifier: AGPL-3.0-or-later
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SessionWizard from '../../frontend/src/components/SessionWizard.vue'
import { mountWithI18n } from './support/mount'

const createAssembly = vi.fn()
const createProcess = vi.fn()
const getProviders = vi.fn()

vi.mock('../../frontend/src/api', () => ({
	api: {
		createAssembly: (...a: unknown[]) => createAssembly(...a),
		createProcess: (...a: unknown[]) => createProcess(...a),
		getProviders: (...a: unknown[]) => getProviders(...a),
	},
	ApiError: class extends Error { status = 0 },
	BASE: '',
}))

const invites = [{ table_number: 1, url: 'u', qr_svg: '<svg/>' }]

beforeEach(() => {
	createAssembly.mockReset().mockResolvedValue({ id: 'a1', invites })
	createProcess.mockReset()
	getProviders.mockReset().mockResolvedValue({ polis: { url: '', configured: false, key_hint: '' } })
})

async function mountWizard() {
	const wrapper = mountWithI18n(SessionWizard)
	await flushPromises()
	return wrapper
}
async function ready() {
	const wrapper = await mountWizard()
	await wrapper.find('#cz-process-name').setValue('Bologna Mobility')
	await wrapper.find('[data-test="process-step-0"] textarea[id*="question"]').setValue('How should local mobility improve?')
	return wrapper
}
function submitButton(wrapper: Awaited<ReturnType<typeof mountWizard>>) {
	return wrapper.find('[data-test="process-save"]')
}

describe('the unified assembly wizard', () => {
	it('starts with one expanded table discussion and no creation-kind choice', async () => {
		const wrapper = await mountWizard()
		expect(wrapper.find('[data-test="wizard-kind"]').exists()).toBe(false)
		expect(wrapper.findAll('.cz-process-step')).toHaveLength(1)
		expect(wrapper.text()).toContain('Table discussion')
		expect(wrapper.find('[data-test="process-step-0"] textarea[id*="question"]').exists()).toBe(true)
		expect(wrapper.find('#cz-process-name').attributes('type')).toBe('text')
		expect(wrapper.find('input[id*="step-title"]').attributes('type')).toBe('text')
		expect(wrapper.find('.cz-process-step__toggle strong').text()).toBe('1. Table discussion')
		expect(wrapper.find('.cz-process-step__toggle span.cz-muted').text()).toBe('30 min')
		expect(wrapper.find('[data-test="process-add-polis"]').exists()).toBe(false)
		expect((wrapper.find('#cz-process-tables').element as HTMLInputElement).value).toBe('1')
		expect((wrapper.find('input[value="orchestrated"]').element as HTMLInputElement).checked).toBe(true)
	})

	it('creates a one-round assembly with its invitations and preserves recording and retention defaults', async () => {
		const wrapper = await ready()
		await wrapper.find('[data-test="process-save"]').trigger('click')
		await flushPromises()

		expect(createProcess).not.toHaveBeenCalled()
		expect(createAssembly).toHaveBeenCalledWith({
			name: 'Bologna Mobility', description: '', language: 'en', recording_mode: 'orchestrated',
			expected_participants: 50, default_table_count: 1, analysis_instructions: '',
			participant_consent: 'required', zero_retention: false, audio_retention_days: null,
			rounds: [{
				title: 'Table discussion', question: 'How should local mobility improve?',
				objective: undefined, duration_minutes: 30,
			}],
		})
		expect(wrapper.emitted('created')?.[0]).toEqual(['a1', invites])
	})

	it('adds multiple discussions, collapses the completed card and reports the total duration', async () => {
		const wrapper = await ready()
		await wrapper.find('[data-test="process-add-citizens"]').trigger('click')
		expect(wrapper.findAll('.cz-process-step')).toHaveLength(2)
		expect(wrapper.find('[data-test="process-step-0"] textarea[id*="question"]').exists()).toBe(false)
		expect(wrapper.find('[data-test="process-step-1"] textarea[id*="question"]').exists()).toBe(true)
		await wrapper.find('[data-test="process-step-1"] textarea[id*="question"]').setValue('What should happen next?')
		await wrapper.find('[data-test="process-step-1"] input[id*="duration"]').setValue(20)
		expect(wrapper.find('[data-test="agenda-total"]').text()).toContain('50 min planned')

		await wrapper.find('[data-test="process-save"]').trigger('click')
		await flushPromises()
		expect(createAssembly.mock.calls[0][0].rounds).toHaveLength(2)
		expect(createAssembly.mock.calls[0][0].rounds[1]).toMatchObject({ question: 'What should happen next?', duration_minutes: 20 })
	})

	it('allows zero planned minutes and keeps five tables in the payload', async () => {
		const wrapper = await ready()
		await wrapper.find('#cz-process-tables').setValue(5)
		await wrapper.find('[data-test="process-step-0"] input[id*="duration"]').setValue(0)
		expect(submitButton(wrapper).attributes('disabled')).toBeUndefined()
		await submitButton(wrapper).trigger('click')
		await flushPromises()
		expect(createAssembly.mock.calls[0][0]).toMatchObject({ default_table_count: 5 })
		expect(createAssembly.mock.calls[0][0].rounds[0]).toMatchObject({ duration_minutes: 0 })
	})

	it('keeps one room with multiple phones at one table', async () => {
		const wrapper = await ready()
		await wrapper.find('#cz-process-tables').setValue(6)
		await wrapper.find('input[value="plenary"]').setValue()
		expect((wrapper.find('#cz-process-tables').element as HTMLInputElement).disabled).toBe(true)
		await submitButton(wrapper).trigger('click')
		await flushPromises()
		expect(createAssembly.mock.calls[0][0]).toMatchObject({ recording_mode: 'plenary', default_table_count: 1 })
	})

	it.each([
		['days', 45, false],
		['zero', undefined, true],
	])('exposes the %s retention choice without changing it silently', async (mode, days, zero) => {
		const wrapper = await ready()
		await wrapper.find('[data-test="process-retention"] summary').trigger('click')
		await wrapper.find(`[data-test="process-retention"] input[value="${mode}"]`).setValue()
		if (mode === 'days') await wrapper.find('[data-test="process-retention"] input[type="number"]').setValue(45)
		await submitButton(wrapper).trigger('click')
		await flushPromises()
		const payload = createAssembly.mock.calls[0][0]
		expect(payload.zero_retention).toBe(zero)
		expect(payload.audio_retention_days).toBe(days)
	})

	it('keeps the agenda and shows the server error after a refusal', async () => {
		createAssembly.mockRejectedValue(new Error('HTTP 503'))
		const wrapper = await ready()
		await submitButton(wrapper).trigger('click')
		await flushPromises()
		expect(wrapper.find('.cz-error').text()).toContain('HTTP 503')
		expect((wrapper.find('#cz-process-name').element as HTMLInputElement).value).toBe('Bologna Mobility')
		expect(wrapper.emitted('created')).toBeUndefined()
	})

	it('allows standalone creation when the optional Polis check fails', async () => {
		getProviders.mockRejectedValue(new Error('offline'))
		const wrapper = await ready()
		expect(wrapper.text()).toContain('You can still create a standalone assembly')
		await submitButton(wrapper).trigger('click')
		await flushPromises()
		expect(createAssembly).toHaveBeenCalledOnce()
	})
})
