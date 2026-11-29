import { Badge, Card, HStack, Heading, IconButton, NativeSelect, SimpleGrid, Spinner, Stack, Stat, Text } from '@chakra-ui/react'
import { Chart, useChart } from '@chakra-ui/charts'
import { useState } from 'react'
import { LuChevronLeft, LuChevronRight } from 'react-icons/lu'
import { Bar, BarChart, CartesianGrid, Line, LineChart, Tooltip, XAxis, YAxis } from 'recharts'

import { useExerciseHistory, useExercisesWithHistory, useMonthlySessions, type ExerciseWithHistory } from '@/api/training'

import { formatDay } from './format'

/**
 * Strength progression per exercise (x = time, y = weight) + sessions per month.
 *
 * Recharts 3 draws nothing unless the chart knows its size: `responsive` lets it take the size
 * of Chakra's Chart.Root box (without it, the page showed an empty gap instead of a chart).
 */
export function ProgressTab() {
  const { data: exercises, isPending } = useExercisesWithHistory()
  const [selectedId, setSelectedId] = useState<number | undefined>(undefined)

  if (isPending) return <Spinner />
  if (!exercises || exercises.length === 0) {
    return <Text color="fg.muted">No training logged yet.</Text>
  }

  const index = Math.max(0, exercises.findIndex((e) => e.id === selectedId))
  const exercise = exercises[index]
  const step = (delta: number) => setSelectedId(exercises[(index + delta + exercises.length) % exercises.length].id)

  return (
    <Stack gap="6">
      <Stack gap="3">
        {/* Exercise picker: dropdown to jump, arrows to step through one by one. */}
        <HStack gap="2" maxW="md">
          <IconButton aria-label="Previous exercise" variant="outline" size="sm" onClick={() => step(-1)}>
            <LuChevronLeft />
          </IconButton>
          <NativeSelect.Root size="sm" flex="1">
            <NativeSelect.Field value={exercise.id} onChange={(e) => setSelectedId(Number(e.target.value))}>
              {groupByFocus(exercises).map(([focus, items]) => (
                <optgroup key={focus} label={focus}>
                  {items.map((e) => (
                    <option key={e.id} value={e.id}>
                      {e.name}
                      {e.in_plan ? '' : ' (off-plan)'}
                    </option>
                  ))}
                </optgroup>
              ))}
            </NativeSelect.Field>
            <NativeSelect.Indicator />
          </NativeSelect.Root>
          <IconButton aria-label="Next exercise" variant="outline" size="sm" onClick={() => step(1)}>
            <LuChevronRight />
          </IconButton>
        </HStack>
        <ExerciseProgress exercise={exercise} />
      </Stack>
      <MonthlySessions />
    </Stack>
  )
}

function groupByFocus(exercises: ExerciseWithHistory[]): [string, ExerciseWithHistory[]][] {
  const groups = new Map<string, ExerciseWithHistory[]>()
  for (const e of exercises) groups.set(e.focus, [...(groups.get(e.focus) ?? []), e])
  return [...groups]
}

const toTime = (iso: string) => new Date(`${iso}T00:00:00`).getTime()
const shortDate = (time: number) => new Date(time).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: '2-digit' })

function ExerciseProgress({ exercise }: { exercise: ExerciseWithHistory }) {
  const { data: history, isPending } = useExerciseHistory(exercise.id)
  const chart = useChart({
    // x as a timestamp, so the gaps between sessions are true to time (not evenly spaced).
    data: (history ?? []).map((point) => ({ time: toTime(point.date), weight: point.weight, sets: point.sets })),
    series: [{ name: 'weight', color: 'teal.solid', label: `Weight (${exercise.unit})` }],
  })

  if (isPending) return <Spinner />
  if (!history || history.length === 0) return <Text color="fg.muted">No entries for this exercise yet.</Text>

  const first = history[0].weight
  const last = history[history.length - 1].weight
  const best = Math.max(...history.map((p) => p.weight))
  const change = first ? ((last - first) / first) * 100 : 0
  const unit = exercise.unit

  return (
    <Card.Root variant="outline">
      <Card.Body gap="4">
        <HStack justify="space-between" wrap="wrap" gap="2">
          <Heading size="sm">
            {exercise.name} · {unit} over time
          </Heading>
          {!exercise.in_plan && <Badge variant="subtle">off-plan</Badge>}
        </HStack>
        <SimpleGrid columns={3} gap="3">
          <Stat.Root size="sm">
            <Stat.Label>Current</Stat.Label>
            <Stat.ValueText>
              {last.toLocaleString('de-DE')} {unit}
            </Stat.ValueText>
          </Stat.Root>
          <Stat.Root size="sm">
            <Stat.Label>Best</Stat.Label>
            <Stat.ValueText>
              {best.toLocaleString('de-DE')} {unit}
            </Stat.ValueText>
          </Stat.Root>
          <Stat.Root size="sm">
            <Stat.Label>Since {formatDay(history[0].date)}</Stat.Label>
            <Stat.ValueText>
              {change >= 0 ? '+' : ''}
              {change.toFixed(1)} %
            </Stat.ValueText>
          </Stat.Root>
        </SimpleGrid>
        {history.length === 1 ? (
          <Text color="fg.muted" textStyle="sm">
            Only one entry so far ({formatDay(history[0].date)}) — the line appears from the second one.
          </Text>
        ) : (
          <Chart.Root maxH="xs" chart={chart}>
            <LineChart responsive data={chart.data} margin={{ top: 8, left: 0, right: 16, bottom: 0 }}>
              <CartesianGrid stroke={chart.color('border.muted')} vertical={false} />
              <XAxis
                dataKey={chart.key('time')}
                type="number"
                scale="time"
                domain={['dataMin', 'dataMax']}
                tickFormatter={shortDate}
                stroke={chart.color('border')}
                tickLine={false}
                minTickGap={24}
                padding={{ left: 12, right: 12 }}
              />
              {/* Plain numbers: the unit is in the title. */}
              <YAxis stroke={chart.color('border')} tickLine={false} axisLine={false} width={40} domain={['auto', 'auto']} />
              <Tooltip
                animationDuration={100}
                cursor={{ stroke: chart.color('border.emphasized'), strokeWidth: 1 }}
                labelFormatter={(time) => shortDate(Number(time))}
                content={<Chart.Tooltip />}
              />
              {chart.series.map((item) => (
                <Line
                  key={item.name}
                  type="linear"
                  isAnimationActive={false}
                  dataKey={chart.key(item.name)}
                  stroke={chart.color(item.color)}
                  strokeWidth={2}
                  dot={{ r: 4, strokeWidth: 2, fill: chart.color('bg') }}
                  activeDot={{ r: 5, strokeWidth: 2, stroke: chart.color('bg') }}
                />
              ))}
            </LineChart>
          </Chart.Root>
        )}
      </Card.Body>
    </Card.Root>
  )
}

function MonthlySessions() {
  const { data: months } = useMonthlySessions()
  const chart = useChart({
    data: (months ?? []).map((m) => ({
      month: new Date(`${m.month}-01T00:00:00`).toLocaleDateString('de-DE', { month: 'short', year: '2-digit' }),
      sessions: m.sessions,
    })),
    series: [{ name: 'sessions', color: 'teal.solid', label: 'Sessions' }],
  })

  if (!months || months.length === 0) return null
  return (
    <Card.Root variant="outline">
      <Card.Body gap="3">
        <Heading size="sm">Sessions per month</Heading>
        <Chart.Root maxH="2xs" chart={chart}>
          <BarChart responsive data={chart.data} margin={{ left: -20 }}>
            <CartesianGrid stroke={chart.color('border.muted')} vertical={false} />
            <XAxis dataKey={chart.key('month')} stroke={chart.color('border')} tickLine={false} />
            <YAxis stroke={chart.color('border')} tickLine={false} axisLine={false} allowDecimals={false} />
            <Tooltip animationDuration={100} cursor={{ fill: chart.color('bg.muted') }} content={<Chart.Tooltip />} />
            {chart.series.map((item) => (
              <Bar
                key={item.name}
                isAnimationActive={false}
                dataKey={chart.key(item.name)}
                fill={chart.color(item.color)}
                radius={[4, 4, 0, 0]}
              />
            ))}
          </BarChart>
        </Chart.Root>
      </Card.Body>
    </Card.Root>
  )
}
