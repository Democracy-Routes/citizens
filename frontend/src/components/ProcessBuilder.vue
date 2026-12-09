<!-- SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
     SPDX-License-Identifier: AGPL-3.0-or-later -->
<script setup lang="ts">
import { mdiArrowDown, mdiArrowUp, mdiChevronDown, mdiChevronRight, mdiDeleteOutline, mdiDragVertical, mdiPlus } from '@mdi/js'
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../api'
import type {
	CitizensProcessConfiguration,
	InviteGenerated,
	PolisProcessConfiguration,
	ProcessStepInput,
	ProcessStepType,
	RecordingMode,
} from '../types'
import CzButton from './ui/CzButton.vue'
import SvgIcon from './ui/SvgIcon.vue'

const { t } = useI18n()
const emit = defineEmits<{ cancel: []; created: [containerId: string, invites: InviteGenerated[]] }>()
const LANGUAGES = ['en', 'it', 'de', 'fr', 'es'] as const

interface DraftStep {
	key: string
	type: ProcessStepType
	title: string
	configuration: CitizensProcessConfiguration | PolisProcessConfiguration
}

let nextKey = 1
function citizensConfiguration(): CitizensProcessConfiguration {
	return {
		question: '', objective: '', duration_minutes: 30, use_previous_results: true,
		table_mode: 'normal', table_size: null, table_count: null, seed: '',
	}
}
function polisConfiguration(): PolisProcessConfiguration {
	return { action: 'new', conversation_id: '' }
}
function makeStep(type: ProcessStepType, tableMode?: 'mixed' | 'homogeneous'): DraftStep {
	const title = t(type === 'CITIZENS_SESSION' ? 'organizer.process.citizensStep' : 'organizer.process.polisStep')
	if (type === 'CITIZENS_SESSION') {
		const configuration = citizensConfiguration()
		if (tableMode) configuration.table_mode = tableMode
		return { key: `draft-${nextKey++}`, type, title, configuration }
	}
	return { key: `draft-${nextKey++}`, type, title, configuration: polisConfiguration() }
}

const TEMPLATES = [
	{ id: 'citizens', types: ['CITIZENS_SESSION'] },
	{ id: 'polis-citizens', types: ['POLIS_POLL', 'CITIZENS_SESSION'] },
	{ id: 'polis', types: ['POLIS_POLL'] },
	{ id: 'citizens-polis', types: ['CITIZENS_SESSION', 'POLIS_POLL'] },
	{ id: 'polis-citizens-polis', types: ['POLIS_POLL', 'CITIZENS_SESSION', 'POLIS_POLL'] },
	{
		id: 'polis-homogeneous-mixed-polis',
		types: ['POLIS_POLL', 'CITIZENS_SESSION', 'CITIZENS_SESSION', 'POLIS_POLL'],
	},
] as const

const templateId = ref<string>('citizens')
const steps = ref<DraftStep[]>([])
const expandedKey = ref('')
function applyTemplate(): void {
	const selected = TEMPLATES.find((template) => template.id === templateId.value) ?? TEMPLATES[0]
	steps.value = selected.types.map((type, index) => makeStep(
		type,
		selected.id === 'polis-homogeneous-mixed-polis' && type === 'CITIZENS_SESSION'
			? (index === 1 ? 'homogeneous' : 'mixed')
			: undefined,
	))
	expandedKey.value = steps.value[0]?.key ?? ''
}
applyTemplate()
watch(templateId, applyTemplate)

const name = ref('')
const description = ref('')
const language = ref('en')
const expectedParticipants = ref(50)
const tableCount = ref(1)
const recordingMode = ref<RecordingMode>('orchestrated')
const analysisInstructions = ref('')
const retentionMode = ref<'default' | 'days' | 'zero'>('default')
const retentionDays = ref(30)
const saving = ref(false)
const error = ref('')
const announcement = ref('')
const draggedIndex = ref<number | null>(null)
const dragOver = ref<number | null>(null)
const polisConfigured = ref(false)
const polisCheckFailed = ref(false)

onMounted(async () => {
	try {
		const providers = await api.getProviders()
		polisConfigured.value = providers.polis?.configured ?? false
	} catch {
		polisCheckFailed.value = true
	}
})

const availableTemplates = computed(() => TEMPLATES.filter((template) =>
	polisConfigured.value || template.types.every((type) => type === 'CITIZENS_SESSION'),
))
const hasPoll = computed(() => steps.value.some((step) => step.type === 'POLIS_POLL'))
const totalDuration = computed(() => steps.value.reduce((total, step) =>
	total + (step.type === 'CITIZENS_SESSION' ? Number(citizens(step).duration_minutes) || 0 : 0), 0,
))
const retentionSummary = computed(() => {
	if (retentionMode.value === 'zero') return t('organizer.setup.overview.retention.zero')
	if (retentionMode.value === 'days') return t('organizer.setup.overview.retention.days', { days: retentionDays.value })
	return t('organizer.setup.overview.retention.default')
})

watch(recordingMode, (mode) => {
	if (mode === 'plenary') tableCount.value = 1
})

function citizens(step: DraftStep): CitizensProcessConfiguration {
	return step.configuration as CitizensProcessConfiguration
}
function polis(step: DraftStep): PolisProcessConfiguration {
	return step.configuration as PolisProcessConfiguration
}
function previousType(index: number): ProcessStepType | null {
	return index > 0 ? steps.value[index - 1].type : null
}
function hasPreviousPolis(index: number): boolean {
	return previousType(index) === 'POLIS_POLL'
}
function stepSummary(step: DraftStep): string {
	const activity = t(step.type === 'CITIZENS_SESSION' ? 'organizer.process.citizensStep' : 'organizer.process.polisStep')
	const customTitle = step.title.trim() && step.title.trim() !== activity ? `${step.title.trim()} · ` : ''
	return step.type === 'CITIZENS_SESSION'
		? `${customTitle}${t('organizer.process.minutes', { minutes: citizens(step).duration_minutes })}`
		: customTitle.replace(/ · $/, '')
}
function addStep(type: ProcessStepType): void {
	const step = makeStep(type)
	steps.value.push(step)
	expandedKey.value = step.key
}
function removeStep(index: number): void {
	if (steps.value.length <= 1) return
	const [removed] = steps.value.splice(index, 1)
	if (expandedKey.value === removed.key) expandedKey.value = steps.value[Math.max(0, index - 1)]?.key ?? ''
}
function move(index: number, offset: number): void {
	const target = index + offset
	if (target < 0 || target >= steps.value.length) return
	const [step] = steps.value.splice(index, 1)
	steps.value.splice(target, 0, step)
	announcement.value = t('organizer.process.moved', { title: step.title, position: target + 1 })
}
function dragStart(index: number, event: DragEvent): void {
	draggedIndex.value = index
	event.dataTransfer?.setData('text/plain', String(index))
	if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move'
}
function drop(index: number): void {
	if (draggedIndex.value !== null) move(draggedIndex.value, index - draggedIndex.value)
	draggedIndex.value = null
	dragOver.value = null
}

const valid = computed(() => {
	if (!name.value.trim() || !steps.value.length || tableCount.value < 1) return false
	return steps.value.every((step, index) => {
		if (!step.title.trim()) return false
		if (step.type === 'POLIS_POLL') {
			const config = polis(step)
			return polisConfigured.value && (config.action === 'new' || !!config.conversation_id.trim())
		}
		const config = citizens(step)
		return config.duration_minutes >= 0 && (
			!!config.question.trim() || (hasPoll.value && hasPreviousPolis(index) && config.use_previous_results)
		)
	})
})

function payloadStep(step: DraftStep, index: number): ProcessStepInput {
	if (step.type === 'POLIS_POLL') {
		return {
			type: step.type,
			title: step.title.trim(),
			configuration: {
				action: polis(step).action,
				conversation_id: polis(step).conversation_id.trim(),
			},
		}
	}
	const config = { ...citizens(step) }
	config.table_size = config.table_size ? Number(config.table_size) : null
	config.table_count = config.table_count ? Number(config.table_count) : null
	if (!hasPreviousPolis(index) || config.table_mode === 'normal') {
		config.table_mode = 'normal'
		config.table_size = null
		config.table_count = null
	}
	return { type: step.type, title: step.title.trim(), configuration: config }
}

async function submit(): Promise<void> {
	saving.value = true
	error.value = ''
	try {
		const assembly = {
			name: name.value.trim(),
			description: description.value,
			language: language.value,
			recording_mode: recordingMode.value,
			expected_participants: expectedParticipants.value,
			default_table_count: tableCount.value,
			analysis_instructions: analysisInstructions.value.trim(),
			participant_consent: 'required' as const,
			...(retentionMode.value === 'zero'
				? { zero_retention: true }
				: {
					zero_retention: false,
					audio_retention_days: retentionMode.value === 'days' ? retentionDays.value : null,
				}),
		}
		if (hasPoll.value) {
			const created = await api.createProcess({
				assembly: { ...assembly, rounds: [] },
				steps: steps.value.map(payloadStep),
			})
			emit('created', created.assembly.id, [])
		} else {
			const created = await api.createAssembly({
				...assembly,
				rounds: steps.value.map((step, index) => ({
					title: step.title.trim() || `${t('organizer.process.citizensStep')} ${index + 1}`,
					question: citizens(step).question.trim(),
					objective: citizens(step).objective.trim() || undefined,
					duration_minutes: citizens(step).duration_minutes,
				})),
			})
			emit('created', created.id, created.invites)
		}
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err)
	} finally {
		saving.value = false
	}
}
</script>

<template>
	<div class="cz-page cz-assembly-wizard" data-test="process-builder">
		<h2>{{ t('organizer.process.title') }}</h2>
		<p class="cz-muted">{{ t('organizer.process.intro') }}</p>
		<div v-if="error" class="cz-error" role="alert">{{ error }}</div>
		<p class="sr-only" aria-live="polite">{{ announcement }}</p>

		<section class="cz-card" aria-labelledby="cz-assembly-information">
			<h3 id="cz-assembly-information">{{ t('organizer.process.assemblyInformation') }}</h3>
			<div class="cz-field">
				<label for="cz-process-name">{{ t('organizer.process.name') }}</label>
				<input id="cz-process-name" v-model="name" type="text" maxlength="200" />
			</div>
			<div class="cz-fieldgrid">
				<div class="cz-field">
					<label for="cz-process-language">{{ t('organizer.shell.sessionWizard.language') }}</label>
					<select id="cz-process-language" v-model="language">
						<option v-for="code in LANGUAGES" :key="code" :value="code">{{ t(`organizer.shell.languages.${code}`) }}</option>
					</select>
				</div>
				<div class="cz-field">
					<label for="cz-process-participants">{{ t('organizer.shell.sessionWizard.participants') }}</label>
					<input id="cz-process-participants" v-model.number="expectedParticipants" type="number" min="0" max="10000" />
				</div>
				<div class="cz-field">
					<label for="cz-process-tables">{{ t('organizer.shell.sessionWizard.tables') }}</label>
					<input id="cz-process-tables" v-model.number="tableCount" type="number" min="1" max="200" :disabled="recordingMode === 'plenary'" />
				</div>
			</div>
			<div class="cz-field">
				<label>{{ t('organizer.shell.sessionWizard.recordingMode') }}</label>
				<div class="cz-row cz-recording-modes">
					<label v-for="mode in ['orchestrated', 'independent', 'plenary']" :key="mode" class="cz-radiocard" :class="{ 'cz-radiocard--checked': recordingMode === mode }">
						<span class="cz-recording-mode__label">
							<input v-model="recordingMode" type="radio" :value="mode" />
							{{ t(`organizer.shell.sessionWizard.${mode}`) }}
						</span>
						<span class="cz-muted cz-recording-mode__hint">{{ t(`organizer.shell.sessionWizard.${mode}Hint`) }}</span>
					</label>
				</div>
			</div>
		</section>

		<section aria-labelledby="cz-assembly-agenda">
			<div class="cz-row cz-row--spread cz-agenda-heading">
				<h3 id="cz-assembly-agenda">{{ t('organizer.process.agenda') }}</h3>
				<p class="cz-muted" data-test="agenda-total">
					{{ t('organizer.process.stepCount', { count: steps.length }) }} · {{ t('organizer.process.totalDuration', { minutes: totalDuration }) }}
				</p>
			</div>
			<ol class="cz-process-steps" :aria-label="t('organizer.process.stepsLabel')">
				<li
					v-for="(step, index) in steps"
					:key="step.key"
					class="cz-card cz-process-step"
					:class="{ 'cz-process-step--over': dragOver === index, 'cz-process-step--collapsed': expandedKey !== step.key }"
					draggable="true"
					:data-test="`process-step-${index}`"
					@dragstart="dragStart(index, $event)"
					@dragend="draggedIndex = null; dragOver = null"
					@dragover.prevent="dragOver = index"
					@drop.prevent="drop(index)"
					@keydown.alt.up.prevent="move(index, -1)"
					@keydown.alt.down.prevent="move(index, 1)">
					<div class="cz-row cz-row--spread cz-process-step__head">
						<div class="cz-row cz-process-step__summary">
							<span class="cz-muted" :title="t('organizer.process.dragHint')"><SvgIcon :path="mdiDragVertical" :size="20" /></span>
							<button class="cz-process-step__toggle" type="button" :aria-expanded="expandedKey === step.key" :aria-controls="`step-fields-${step.key}`" @click="expandedKey = expandedKey === step.key ? '' : step.key">
								<SvgIcon :path="expandedKey === step.key ? mdiChevronDown : mdiChevronRight" :size="20" />
								<strong>{{ index + 1 }}. {{ step.type === 'CITIZENS_SESSION' ? t('organizer.process.citizensStep') : t('organizer.process.polisStep') }}</strong>
								<span v-if="stepSummary(step)" class="cz-muted">{{ stepSummary(step) }}</span>
							</button>
						</div>
						<div class="cz-row">
							<CzButton small variant="tertiary" :icon="mdiArrowUp" :disabled="index === 0" :label="t('organizer.process.moveUp', { title: step.title })" data-test="process-move-up" @click="move(index, -1)" />
							<CzButton small variant="tertiary" :icon="mdiArrowDown" :disabled="index === steps.length - 1" :label="t('organizer.process.moveDown', { title: step.title })" data-test="process-move-down" @click="move(index, 1)" />
							<CzButton small variant="tertiary" :icon="mdiDeleteOutline" :disabled="steps.length === 1" :label="t('organizer.process.removeStep', { title: step.title })" data-test="process-remove-step" @click="removeStep(index)" />
						</div>
					</div>
					<div v-if="expandedKey === step.key" :id="`step-fields-${step.key}`" class="cz-process-step__fields">
						<p v-if="index > 0 && hasPoll" class="cz-muted cz-process-step__provenance">
							<template v-if="hasPreviousPolis(index)">{{ t('organizer.process.fromPolis') }}</template>
							<template v-else-if="step.type === 'POLIS_POLL'">{{ t('organizer.process.fromCitizens') }}</template>
							<template v-else>{{ t('organizer.process.fromSameType') }}</template>
						</p>
						<div class="cz-field">
							<label :for="`cz-process-step-title-${step.key}`">{{ t('organizer.process.stepTitle') }}</label>
							<input :id="`cz-process-step-title-${step.key}`" v-model="step.title" type="text" maxlength="200" />
						</div>

						<template v-if="step.type === 'CITIZENS_SESSION'">
							<div class="cz-field">
								<label :for="`cz-process-question-${step.key}`">{{ t('organizer.shell.sessionWizard.question') }}</label>
								<textarea :id="`cz-process-question-${step.key}`" v-model="citizens(step).question" rows="2" maxlength="4000"></textarea>
							</div>
							<div class="cz-field">
								<label :for="`cz-process-objective-${step.key}`">{{ t('organizer.shell.sessionWizard.objective') }}</label>
								<textarea :id="`cz-process-objective-${step.key}`" v-model="citizens(step).objective" rows="2" maxlength="2000"></textarea>
								<span class="cz-muted cz-field-hint">{{ t('organizer.shell.sessionWizard.objectiveHint') }}</span>
							</div>
							<div class="cz-field">
								<label :for="`cz-process-duration-${step.key}`">{{ t('organizer.shell.sessionWizard.duration') }}</label>
								<input :id="`cz-process-duration-${step.key}`" v-model.number="citizens(step).duration_minutes" type="number" min="0" max="600" />
								<span v-if="citizens(step).duration_minutes === 0" class="cz-muted cz-field-hint">{{ t('organizer.setup.overview.rounds.noPlannedTime') }}</span>
							</div>
							<details v-if="hasPreviousPolis(index)" class="cz-advanced-options">
								<summary>{{ t('organizer.process.advancedIntegration') }}</summary>
								<label class="cz-process-check">
									<input v-model="citizens(step).use_previous_results" type="checkbox" />
									{{ t('organizer.process.useResults') }}
								</label>
								<div class="cz-field">
									<label :for="`cz-process-table-mode-${step.key}`">{{ t('organizer.process.tableMode') }}</label>
									<select :id="`cz-process-table-mode-${step.key}`" v-model="citizens(step).table_mode" data-test="process-table-mode">
										<option value="normal">{{ t('organizer.process.tableNormal') }}</option>
										<option value="mixed">{{ t('organizer.process.tableMixed') }}</option>
										<option value="homogeneous">{{ t('organizer.process.tableHomogeneous') }}</option>
									</select>
									<span class="cz-muted">{{ t('organizer.process.tableModeHint') }}</span>
								</div>
								<div v-if="citizens(step).table_mode !== 'normal'" class="cz-fieldgrid">
									<div class="cz-field">
										<label :for="`cz-process-table-size-${step.key}`">{{ t('organizer.process.tableSize') }}</label>
										<input :id="`cz-process-table-size-${step.key}`" v-model.number="citizens(step).table_size" type="number" min="1" max="200" />
									</div>
									<div class="cz-field">
										<label :for="`cz-process-table-count-${step.key}`">{{ t('organizer.process.tableCount') }}</label>
										<input :id="`cz-process-table-count-${step.key}`" v-model.number="citizens(step).table_count" type="number" min="1" max="200" />
									</div>
									<div class="cz-field">
										<label :for="`cz-process-seed-${step.key}`">{{ t('organizer.process.seed') }}</label>
										<input :id="`cz-process-seed-${step.key}`" v-model="citizens(step).seed" maxlength="120" />
									</div>
								</div>
							</details>
						</template>

						<template v-else>
							<div class="cz-row">
								<label class="cz-radiocard" :class="{ 'cz-radiocard--checked': polis(step).action === 'new' }">
									<input v-model="polis(step).action" type="radio" value="new" :name="`polis-action-${step.key}`" />
									{{ t('organizer.process.newPoll') }}
								</label>
								<label class="cz-radiocard" :class="{ 'cz-radiocard--checked': polis(step).action === 'attach' }">
									<input v-model="polis(step).action" type="radio" value="attach" :name="`polis-action-${step.key}`" />
									{{ t('organizer.process.attachPoll') }}
								</label>
							</div>
							<div v-if="polis(step).action === 'attach'" class="cz-field">
								<label :for="`cz-process-conversation-${step.key}`">{{ t('organizer.process.conversationId') }}</label>
								<input :id="`cz-process-conversation-${step.key}`" v-model="polis(step).conversation_id" maxlength="120" />
							</div>
						</template>
					</div>
				</li>
			</ol>
			<div class="cz-row">
				<CzButton :icon="mdiPlus" data-test="process-add-citizens" @click="addStep('CITIZENS_SESSION')">{{ t('organizer.process.addCitizens') }}</CzButton>
				<CzButton v-if="polisConfigured" :icon="mdiPlus" data-test="process-add-polis" @click="addStep('POLIS_POLL')">{{ t('organizer.process.addPolis') }}</CzButton>
			</div>
			<p v-if="polisCheckFailed" class="cz-muted cz-field-hint">{{ t('organizer.process.polisCheckFailed') }}</p>
		</section>

		<details class="cz-card cz-wizard-details">
			<summary>{{ t('organizer.process.additionalSettings') }}</summary>
			<div class="cz-field">
				<label for="cz-process-description">{{ t('organizer.process.description') }}</label>
				<textarea id="cz-process-description" v-model="description" rows="2"></textarea>
			</div>
			<div class="cz-field">
				<label for="cz-process-template">{{ t('organizer.process.template') }}</label>
				<select id="cz-process-template" v-model="templateId" data-test="process-template">
					<option v-for="template in availableTemplates" :key="template.id" :value="template.id">
						{{ t(`organizer.process.templates.${template.id}`) }}
					</option>
				</select>
				<span class="cz-muted cz-field-hint">{{ t('organizer.process.templateHint') }}</span>
			</div>
			<div class="cz-field">
				<label for="cz-process-analysis">{{ t('organizer.shell.sessionWizard.analysis') }}</label>
				<textarea id="cz-process-analysis" v-model="analysisInstructions" rows="2"></textarea>
			</div>
		</details>

		<details class="cz-card cz-wizard-details" data-test="process-retention">
			<summary>{{ t('organizer.process.privacyRetention') }} <span class="cz-muted">· {{ retentionSummary }}</span></summary>
			<div class="cz-field">
				<label><input v-model="retentionMode" type="radio" value="default" /> {{ t('organizer.setup.overview.retention.default') }}</label>
				<label><input v-model="retentionMode" type="radio" value="days" /> {{ t('organizer.setup.overview.retention.days', { days: retentionDays }) }}</label>
				<input v-if="retentionMode === 'days'" v-model.number="retentionDays" type="number" min="1" max="3650" />
				<label><input v-model="retentionMode" type="radio" value="zero" /> {{ t('organizer.setup.overview.retention.zero') }}</label>
				<span class="cz-muted cz-field-hint">{{ t('organizer.setup.overview.retention.zeroHelp') }}</span>
			</div>
		</details>

		<p class="cz-muted">{{ hasPoll ? t('organizer.process.draftNotice') : t('organizer.process.createNotice') }}</p>
		<div class="cz-row cz-wizard-actions">
			<CzButton variant="tertiary" @click="emit('cancel')">{{ t('organizer.shell.sessionWizard.cancel') }}</CzButton>
			<CzButton variant="primary" :disabled="saving || !valid" data-test="process-save" @click="submit">
				{{ saving ? t('organizer.process.creating') : t('organizer.process.create') }}
			</CzButton>
		</div>
	</div>
</template>

<style>
#citizens-app .cz-assembly-wizard { max-width: 860px; }
#citizens-app .cz-process-steps { list-style: none; padding: 0; margin: 12px 0; }
#citizens-app .cz-process-step { position: relative; margin-bottom: 10px; }
#citizens-app .cz-process-step--collapsed { padding-top: 10px; padding-bottom: 10px; }
#citizens-app .cz-process-step--over { border-color: var(--cz-primary); box-shadow: 0 -3px 0 var(--cz-primary); }
#citizens-app .cz-process-step__head { gap: 8px; }
#citizens-app .cz-process-step__summary { min-width: 0; flex: 1; }
#citizens-app .cz-process-step__toggle { display: flex; align-items: center; gap: 7px; min-width: 0; padding: 4px 0; border: 0; background: transparent; color: inherit; text-align: left; cursor: pointer; }
#citizens-app .cz-process-step__toggle > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#citizens-app .cz-process-step__fields { margin-top: 14px; }
#citizens-app .cz-process-step__provenance { font-size: 0.8125rem; }
#citizens-app .cz-process-check { display: flex; gap: 8px; align-items: center; margin: 8px 0 16px; }
#citizens-app .cz-recording-modes { align-items: stretch; }
#citizens-app .cz-recording-modes .cz-radiocard { flex: 1; min-width: 200px; align-items: flex-start; flex-direction: column; gap: 4px; }
#citizens-app .cz-recording-mode__label { display: flex; align-items: center; gap: 8px; }
#citizens-app .cz-recording-mode__hint, #citizens-app .cz-field-hint { font-size: 0.78rem; font-weight: 400; }
#citizens-app .cz-agenda-heading { align-items: baseline; margin-top: 18px; }
#citizens-app .cz-agenda-heading p { margin: 0; font-size: 0.85rem; }
#citizens-app .cz-wizard-details { margin-top: 12px; }
#citizens-app .cz-wizard-details > summary { cursor: pointer; }
#citizens-app .cz-wizard-details > :not(summary) { margin-top: 14px; }
#citizens-app .cz-advanced-options { margin: 10px 0; }
#citizens-app .cz-advanced-options > summary { cursor: pointer; }
#citizens-app .cz-wizard-actions { justify-content: flex-end; }
@media (max-width: 640px) {
	#citizens-app .cz-process-step__head { align-items: flex-start; flex-direction: column; }
	#citizens-app .cz-process-step__toggle { align-items: flex-start; flex-wrap: wrap; }
	#citizens-app .cz-process-step__toggle > span { flex-basis: 100%; white-space: normal; }
	#citizens-app .cz-process-step--collapsed .cz-process-step__head { align-items: center; flex-direction: row; }
	#citizens-app .cz-process-step--collapsed .cz-process-step__summary { gap: 4px; }
	#citizens-app .cz-process-step--collapsed .cz-process-step__toggle > span { flex-basis: auto; }
	#citizens-app .cz-process-step--collapsed .cz-process-step__head > .cz-row:last-child { flex-shrink: 0; }
	#citizens-app .cz-recording-modes { flex-direction: column; }
	#citizens-app .cz-agenda-heading { align-items: flex-start; flex-direction: column; gap: 2px; }
}
</style>
