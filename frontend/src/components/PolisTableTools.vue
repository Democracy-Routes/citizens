<!-- SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
     SPDX-License-Identifier: AGPL-3.0-or-later -->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../api'
import type { AssemblyDetail, PolisCycle, PolisParticipantLinkRow, PolisTablePlan } from '../types'
import CzButton from './ui/CzButton.vue'
import CzConfirm from './ui/CzConfirm.vue'
import { toast } from './ui/toast'

const props = defineProps<{ assembly: AssemblyDetail; cycle: PolisCycle }>()
const { t } = useI18n()
const rows = ref<PolisParticipantLinkRow[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const consented = ref<Set<string>>(new Set())
const urls = ref<Record<string, string>>({})
const mode = ref<'mixed' | 'homogeneous'>('mixed')
const roundId = ref('')
const tableSize = ref(5)
const plan = ref<PolisTablePlan | null>(null)
const confirmApply = ref(false)
const revokeTarget = ref<PolisParticipantLinkRow | null>(null)
const rounds = computed(() => props.assembly.rounds.filter((round) => round.status === 'NOT_STARTED'))

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err)
}

async function load(): Promise<void> {
	loading.value = true
	try {
		rows.value = (await api.listPolisParticipantLinks(props.assembly.id, props.cycle.id)).participants
		error.value = ''
	} catch (err) { error.value = message(err) } finally { loading.value = false }
}

function reset(): void {
	plan.value = null
	confirmApply.value = false
	revokeTarget.value = null
	roundId.value = rounds.value[0]?.id ?? ''
}

onMounted(() => { reset(); void load() })
watch(() => props.cycle.id, () => { reset(); void load() })

function toggleConsent(id: string, checked: boolean): void {
	const next = new Set(consented.value)
	if (checked) next.add(id)
	else next.delete(id)
	consented.value = next
}

async function issue(row: PolisParticipantLinkRow): Promise<void> {
	if (!consented.value.has(row.participant_id)) return
	busy.value = true
	try {
		const result = await api.issuePolisParticipantLink(props.assembly.id, props.cycle.id, row.participant_id, true)
		urls.value = { ...urls.value, [row.participant_id]: result.url }
		toast(t('organizer.results.polisTables.linkIssued', { who: row.label }))
		await load()
	} catch (err) { error.value = message(err) } finally { busy.value = false }
}

async function revoke(): Promise<void> {
	if (!revokeTarget.value) return
	const id = revokeTarget.value.participant_id
	busy.value = true
	try {
		await api.revokePolisParticipantLink(props.assembly.id, props.cycle.id, id)
		const next = { ...urls.value }
		delete next[id]
		urls.value = next
		revokeTarget.value = null
		toast(t('organizer.results.polisTables.linkRevoked'))
		await load()
	} catch (err) { error.value = message(err) } finally { busy.value = false }
}

async function refreshMappings(): Promise<void> {
	busy.value = true
	try {
		await api.refreshPolisParticipantLinks(props.assembly.id, props.cycle.id)
		toast(t('organizer.results.polisTables.refreshQueued'))
		window.setTimeout(() => void load(), 3000)
	} catch (err) { error.value = message(err) } finally { busy.value = false }
}

async function preview(): Promise<void> {
	if (!roundId.value) return
	busy.value = true
	try {
		plan.value = await api.previewPolisTables(props.assembly.id, props.cycle.id, {
			round_id: roundId.value, mode: mode.value, table_size: tableSize.value,
		})
		error.value = ''
	} catch (err) { error.value = message(err) } finally { busy.value = false }
}

async function apply(): Promise<void> {
	if (!plan.value) return
	confirmApply.value = false
	busy.value = true
	try {
		plan.value = await api.applyPolisTablePlan(props.assembly.id, plan.value.id)
		toast(t('organizer.results.polisTables.applied'))
	} catch (err) { error.value = message(err) } finally { busy.value = false }
}
</script>

<template>
	<details data-test="polis-table-tools">
		<summary>{{ t('organizer.results.polisTables.advanced') }}</summary>
		<p class="cz-muted" style="font-size: 0.8125rem">{{ t('organizer.results.polisTables.privacy') }}</p>
		<p v-if="error" class="cz-error" role="alert">{{ error }}</p>
		<CzButton small :disabled="busy || loading" data-test="polis-mapping-refresh" @click="refreshMappings">
			{{ t('organizer.results.polisTables.refresh') }}
		</CzButton>
		<div v-for="row in rows" :key="row.participant_id" class="cz-row" style="margin-top: 8px; flex-wrap: wrap" data-test="polis-participant-link">
			<strong>{{ row.label }}</strong>
			<span class="cz-muted" style="font-size: 0.8125rem">
				{{ row.link ? t(`organizer.results.polisTables.linkState.${row.link.state}`) : t('organizer.results.polisTables.notLinked') }}
				<template v-if="row.link?.mapping_state === 'MAPPED'">
					· {{ t('organizer.results.polisTables.group', { id: row.link.group_id }) }}
				</template>
				<template v-else-if="row.link?.mapping_state === 'UNGROUPED'"> · {{ t('organizer.results.polisTables.ungrouped') }}</template>
			</span>
			<template v-if="!row.link || row.link.state !== 'ISSUED'">
				<label style="font-size: 0.8125rem">
					<input
					type="checkbox"
					:checked="consented.has(row.participant_id)"
					:data-test="`polis-consent-${row.participant_id}`"
					@change="toggleConsent(row.participant_id, ($event.target as HTMLInputElement).checked)" />
					{{ t('organizer.results.polisTables.consent') }}
				</label>
				<CzButton small :disabled="busy || !consented.has(row.participant_id)" :data-test="`polis-issue-${row.participant_id}`" @click="issue(row)">
					{{ t('organizer.results.polisTables.issue') }}
				</CzButton>
			</template>
			<CzButton v-else small variant="tertiary" :disabled="busy" :data-test="`polis-revoke-${row.participant_id}`" @click="revokeTarget = row">
				{{ t('organizer.results.polisTables.revoke') }}
			</CzButton>
			<code v-if="urls[row.participant_id]" style="font-size: 0.7rem; word-break: break-all">{{ urls[row.participant_id] }}</code>
		</div>

		<div style="margin-top: 14px; border-top: 1px solid var(--cz-border); padding-top: 12px">
			<div class="cz-row" style="flex-wrap: wrap">
				<label>{{ t('organizer.results.polisTables.round') }}
					<select v-model="roundId" data-test="polis-table-round">
						<option v-for="round in rounds" :key="round.id" :value="round.id">{{ round.position }} · {{ round.title }}</option>
					</select>
				</label>
				<label>{{ t('organizer.results.polisTables.mode') }}
					<select v-model="mode" data-test="polis-table-mode">
						<option value="mixed">{{ t('organizer.results.polisTables.mixed') }}</option>
						<option value="homogeneous">{{ t('organizer.results.polisTables.homogeneous') }}</option>
					</select>
				</label>
				<label>{{ t('organizer.results.polisTables.tableSize') }}
					<input v-model.number="tableSize" type="number" min="1" style="width: 70px" data-test="polis-table-size" />
				</label>
				<CzButton small :disabled="busy || !roundId" data-test="polis-table-preview" @click="preview">
					{{ t('organizer.results.polisTables.preview') }}
				</CzButton>
			</div>
			<div v-if="plan" data-test="polis-table-plan">
				<p v-for="warning in plan.preview.warnings" :key="warning.code" class="cz-seed-warn" style="font-size: 0.8125rem">
					{{ t(`organizer.results.polisTables.warning.${warning.code}`) }}
				</p>
				<ul style="font-size: 0.875rem">
					<li v-for="table in plan.preview.tables" :key="table.number" data-test="polis-table-summary">
						{{ t('organizer.results.polisTables.tableSummary', { number: table.number, size: table.size, capacity: table.capacity }) }}
					</li>
				</ul>
				<p class="cz-muted" style="font-size: 0.8125rem">
					{{ t('organizer.results.polisTables.counts', { ungrouped: plan.preview.ungrouped.length, unassigned: plan.preview.unassigned.length }) }}
				</p>
				<CzButton small variant="primary" :disabled="busy || plan.status === 'APPLIED'" data-test="polis-table-apply" @click="confirmApply = true">
					{{ plan.status === 'APPLIED' ? t('organizer.results.polisTables.applied') : t('organizer.results.polisTables.apply') }}
				</CzButton>
			</div>
		</div>
	</details>

	<CzConfirm
		v-if="confirmApply && plan"
		:title="t('organizer.results.polisTables.applyTitle')"
		:message="t('organizer.results.polisTables.applyBody')"
		:confirm-label="t('organizer.results.polisTables.apply')"
		@confirm="apply"
		@cancel="confirmApply = false" />
	<CzConfirm
		v-if="revokeTarget"
		:title="t('organizer.results.polisTables.revokeTitle')"
		:message="t('organizer.results.polisTables.revokeBody', { who: revokeTarget.label })"
		:confirm-label="t('organizer.results.polisTables.revoke')"
		tone="danger"
		@confirm="revoke"
		@cancel="revokeTarget = null" />
</template>
