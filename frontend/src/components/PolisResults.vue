<!-- SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
     SPDX-License-Identifier: AGPL-3.0-or-later -->
<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { JobInfo, PolisResultsPayload } from '../types'

const props = defineProps<{
	result?: PolisResultsPayload | null
	latestStatus?: string | null
	job?: JobInfo | null
	detailed?: boolean
}>()
const { t } = useI18n()

const live = computed(() => ['QUEUED', 'RUNNING', 'RETRY'].includes(props.job?.state ?? ''))
const failed = computed(() => props.job?.state === 'FAILED')
const generatedAt = computed(() => {
	const raw = props.result?.generated_at
	if (!raw) return ''
	const date = new Date(raw)
	return Number.isNaN(date.getTime()) ? raw : date.toLocaleString()
})
const groups = computed(() => props.result?.groups ?? [])
const statements = computed(() => new Map(props.result?.statements.map((statement) => [statement.tid, statement.text]) ?? []))
</script>

<template>
	<div data-test="polis-results">
		<p v-if="live" class="cz-muted" data-test="polis-refresh-status">
			{{ t('organizer.results.polisResults.refreshing') }}
		</p>
		<p v-else-if="failed" class="cz-error" role="alert" data-test="polis-refresh-status">
			{{ t('organizer.results.polisResults.failed', { detail: job?.failure_detail || job?.failure_reason || '' }) }}
		</p>
		<p v-else-if="latestStatus === 'not_ready'" class="cz-muted" data-test="polis-refresh-status">
			{{ t('organizer.results.polisResults.notReady') }}
		</p>
		<p v-else-if="!result" class="cz-muted" data-test="polis-refresh-status">
			{{ t('organizer.results.polisResults.empty') }}
		</p>

		<template v-if="result">
			<p v-if="generatedAt" class="cz-muted" style="margin: 8px 0; font-size: 0.8125rem" data-test="polis-generated">
				{{ t('organizer.results.polisResults.generatedAt', { date: generatedAt }) }}
			</p>
			<p style="margin: 8px 0; font-size: 0.875rem" data-test="polis-participation">
				{{ t('organizer.results.polisResults.participation', {
					voters: result.participation.voters,
					participants: result.participation.participants,
					analysis: result.participation.voters_in_analysis,
				}) }}
			</p>
			<p class="cz-muted" style="margin: 4px 0 12px; font-size: 0.8125rem" data-test="polis-votes">
				{{ t('organizer.results.polisResults.votes', {
					total: result.votes.total, agree: result.votes.agree,
					disagree: result.votes.disagree, pass: result.votes.pass,
				}) }}
			</p>

			<div v-for="direction in (['agree', 'disagree'] as const)" :key="direction" style="margin-top: 10px">
				<template v-if="result.consensus[direction].length">
					<h4 style="font-size: 0.875rem">{{ t(`organizer.results.polisResults.consensus.${direction}`) }}</h4>
					<ul style="margin: 4px 0; padding-left: 20px; font-size: 0.875rem" :data-test="`polis-consensus-${direction}`">
						<li v-for="entry in result.consensus[direction]" :key="entry.tid">
							{{ entry.text }}
							<span class="cz-muted">{{ t('organizer.results.polisResults.consensusCount', { success: entry.n_success, trials: entry.n_trials }) }}</span>
						</li>
					</ul>
				</template>
			</div>

			<template v-if="groups.length">
				<h4 style="font-size: 0.875rem; margin-top: 12px">{{ t('organizer.results.polisResults.groups') }}</h4>
				<div v-for="group in groups" :key="group.id" style="margin-top: 8px" data-test="polis-group">
					<strong style="font-size: 0.875rem">
						{{ t('organizer.results.polisResults.group', { number: group.id + 1, size: group.size }) }}
					</strong>
					<ul v-if="detailed" style="margin: 4px 0; padding-left: 20px; font-size: 0.8125rem">
						<template v-for="statement in group.statements" :key="statement.tid">
							<li v-if="statement.representative">
								{{ t(`organizer.results.polisResults.representative.${statement.representative.direction}`, {
									text: statements.get(statement.tid) ?? '',
									agree: statement.agree, disagree: statement.disagree, pass: statement.pass,
								}) }}
							</li>
						</template>
					</ul>
				</div>
			</template>
		</template>
	</div>
</template>
