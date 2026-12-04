<!-- SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
     SPDX-License-Identifier: AGPL-3.0-or-later -->
<script setup lang="ts">
import { mdiArrowDown, mdiArrowUp, mdiPlayCircleOutline } from '@mdi/js'
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, api } from '../api'
import type { CitizensProcessConfiguration, ProcessDetail, ProcessStep } from '../types'
import CzButton from './ui/CzButton.vue'
import CzConfirm from './ui/CzConfirm.vue'
import CzStatusPill from './ui/CzStatusPill.vue'

const props = defineProps<{ assemblyId: string; process: ProcessDetail }>()
const emit = defineEmits<{
	updated: [process: ProcessDetail]
	refresh: []
	open: [tab: 'monitor' | 'seeds' | 'report', roundId?: string]
}>()
const { t } = useI18n()
const busy = ref(false)
const error = ref('')
const pending = ref<{ action: 'activate_step' | 'complete_step' | 'retry_step'; step: ProcessStep } | null>(null)

const current = computed(() => props.process.steps.find((step) => step.id === props.process.current_step_id) ?? null)
const pendingTitle = computed(() => pending.value?.action === 'complete_step'
	? t('organizer.process.completeTitle')
	: t('organizer.process.activateTitle'))
const pendingMessage = computed(() => {
	if (!pending.value) return ''
	return pending.value.action === 'complete_step'
		? t('organizer.process.completeMessage', { title: pending.value.step.title })
		: t('organizer.process.activateMessage', { title: pending.value.step.title })
})
const pendingLabel = computed(() => pending.value?.action === 'complete_step'
	? t('organizer.process.confirmComplete')
	: t('organizer.process.confirmActivate'))

function citizens(step: ProcessStep): CitizensProcessConfiguration {
	return step.configuration as CitizensProcessConfiguration
}
function actionLabel(action: string): string {
	if (action === 'complete_step') return t('organizer.process.nextComplete')
	if (action === 'retry_step') return t('organizer.process.nextRetry')
	return t('organizer.process.nextActivate')
}
function requestAction(step: ProcessStep): void {
	const action = props.process.next_action
	if (action?.step_id === step.id) pending.value = { action: action.type, step }
}
async function runAction(): Promise<void> {
	if (!pending.value) return
	const { action, step } = pending.value
	busy.value = true
	error.value = ''
	try {
		const updated = action === 'complete_step'
			? await api.completeProcessStep(props.assemblyId, step.id, props.process.revision)
			: await api.activateProcessStep(props.assemblyId, step.id, props.process.revision)
		pending.value = null
		emit('updated', updated)
	} catch (err) {
		if (err instanceof ApiError && err.status === 409) {
			error.value = t('organizer.process.conflict')
			pending.value = null
			emit('refresh')
		} else {
			pending.value = null
			error.value = err instanceof Error ? err.message : String(err)
		}
	} finally {
		busy.value = false
	}
}
function canMoveUp(index: number): boolean {
	return index > 0 && props.process.steps[index].status === 'PLANNED' && props.process.steps[index - 1].status === 'PLANNED'
}
function canMoveDown(index: number): boolean {
	return index < props.process.steps.length - 1 && props.process.steps[index].status === 'PLANNED' && props.process.steps[index + 1].status === 'PLANNED'
}
async function move(index: number, offset: number): Promise<void> {
	if (offset < 0 ? !canMoveUp(index) : !canMoveDown(index)) return
	busy.value = true
	error.value = ''
	const ids = props.process.steps.map((step) => step.id)
	const [id] = ids.splice(index, 1)
	ids.splice(index + offset, 0, id)
	try {
		emit('updated', await api.reorderProcessSteps(props.assemblyId, props.process.revision, ids))
	} catch (err) {
		if (err instanceof ApiError && err.status === 409) {
			error.value = t('organizer.process.conflict')
			emit('refresh')
		} else {
			error.value = err instanceof Error ? err.message : String(err)
		}
	} finally {
		busy.value = false
	}
}
</script>

<template>
	<section class="cz-card cz-process-detail" data-test="process-timeline">
		<div class="cz-row cz-row--spread">
			<div>
				<p class="cz-muted cz-eyebrow">{{ t('organizer.process.processEyebrow') }}</p>
				<h3>{{ current ? current.title : t('organizer.process.processComplete') }}</h3>
				<p v-if="current" class="cz-muted">
					{{ t('organizer.process.currentStep', { position: current.position, count: process.steps.length }) }}
				</p>
			</div>
			<CzButton
				v-if="process.next_action && current"
				variant="primary"
				:icon="mdiPlayCircleOutline"
				:disabled="busy"
				data-test="process-next-action"
				@click="requestAction(current)">
				{{ actionLabel(process.next_action.type) }}
			</CzButton>
		</div>
		<div v-if="error" class="cz-error" role="alert">{{ error }}</div>
		<ol class="cz-process-detail__steps">
			<li
				v-for="(step, index) in process.steps"
				:key="step.id"
				class="cz-process-detail__step"
				:class="{ 'cz-process-detail__step--current': step.id === process.current_step_id }"
				:data-test="`process-detail-step-${step.position}`">
				<div class="cz-process-detail__number">{{ step.position }}</div>
				<div class="cz-process-detail__body">
					<div class="cz-row cz-row--spread">
						<div>
							<strong>{{ step.title }}</strong>
							<p class="cz-muted">
								{{ step.type === 'CITIZENS_SESSION' ? t('organizer.process.citizensStep') : t('organizer.process.polisStep') }}
								<template v-if="step.type === 'CITIZENS_SESSION' && citizens(step).table_mode !== 'normal'">
									· {{ t(`organizer.process.table${citizens(step).table_mode === 'mixed' ? 'Mixed' : 'Homogeneous'}`) }}
								</template>
							</p>
						</div>
						<CzStatusPill :status="step.status" :label="t(`organizer.process.status.${step.status}`)" :pulse="false" />
					</div>
					<p v-if="step.provenance" class="cz-muted">
						<template v-if="step.provenance.source_snapshot_id">
							{{ t('organizer.process.snapshotProvenance', { id: step.provenance.source_snapshot_id }) }}
						</template>
						<template v-else-if="step.type === 'CITIZENS_SESSION'">{{ t('organizer.process.fromPolis') }}</template>
						<template v-else>{{ t('organizer.process.fromCitizens') }}</template>
					</p>
					<div class="cz-row">
						<CzButton
							v-if="step.round_id"
							small
							variant="tertiary"
							@click="emit('open', 'monitor', step.round_id)">
							{{ t('organizer.process.openSession') }}
						</CzButton>
						<CzButton
							v-if="step.cycle_id"
							small
							variant="tertiary"
							@click="emit('open', 'seeds')">
							{{ t('organizer.process.openResults') }}
						</CzButton>
						<a
							v-if="step.cycle?.url"
							class="cz-btn cz-btn--tertiary cz-btn--small"
							:href="step.cycle.url"
							target="_blank"
							rel="noopener noreferrer">
							{{ t('organizer.process.openPoll') }}
						</a>
						<span v-if="step.status !== 'PLANNED' && step.status !== 'READY'" class="cz-muted">{{ t('organizer.process.locked') }}</span>
					</div>
				</div>
				<div class="cz-process-detail__moves">
					<CzButton small variant="tertiary" :icon="mdiArrowUp" :disabled="busy || !canMoveUp(index)" :label="t('organizer.process.moveUp', { title: step.title })" data-test="process-detail-move-up" @click="move(index, -1)" />
					<CzButton small variant="tertiary" :icon="mdiArrowDown" :disabled="busy || !canMoveDown(index)" :label="t('organizer.process.moveDown', { title: step.title })" data-test="process-detail-move-down" @click="move(index, 1)" />
				</div>
			</li>
		</ol>
	</section>
	<CzConfirm
		v-if="pending"
		:title="pendingTitle"
		:message="pendingMessage"
		:confirm-label="pendingLabel"
		@confirm="runAction"
		@cancel="pending = null" />
</template>

<style>
#citizens-app .cz-process-detail { margin: 12px 0; }
#citizens-app .cz-process-detail__steps { list-style: none; padding: 0; margin: 16px 0 0; }
#citizens-app .cz-process-detail__step { display: flex; gap: 12px; align-items: flex-start; padding: 12px 0; border-top: 1px solid var(--cz-border); }
#citizens-app .cz-process-detail__step--current { border-left: 3px solid var(--cz-primary); padding-left: 10px; }
#citizens-app .cz-process-detail__number { display: flex; align-items: center; justify-content: center; flex: 0 0 28px; height: 28px; border-radius: 50%; background: color-mix(in srgb, var(--cz-primary) 14%, var(--cz-bg)); font-weight: 700; }
#citizens-app .cz-process-detail__body { flex: 1; min-width: 0; }
#citizens-app .cz-process-detail__body p { margin: 4px 0; font-size: 0.8125rem; }
#citizens-app .cz-process-detail__moves { display: flex; gap: 2px; }
@media (max-width: 640px) {
	#citizens-app .cz-process-detail__step { flex-wrap: wrap; }
	#citizens-app .cz-process-detail__moves { margin-left: 40px; }
}
</style>
