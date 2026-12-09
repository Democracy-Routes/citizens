<!-- SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
     SPDX-License-Identifier: AGPL-3.0-or-later -->
<script setup lang="ts">
import type { InviteGenerated } from '../types'
import ProcessBuilder from './ProcessBuilder.vue'

const emit = defineEmits<{ cancel: []; created: [containerId: string, invites: InviteGenerated[]] }>()
</script>

<template>
	<ProcessBuilder
		@cancel="emit('cancel')"
		@created="(id, invites) => emit('created', id, invites)" />
</template>
