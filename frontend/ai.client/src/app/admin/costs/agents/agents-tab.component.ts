import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroChevronDown, heroChevronRight, heroChevronUp } from '@ng-icons/heroicons/outline';
import { CostTrendsChartComponent } from '../components/cost-trends-chart.component';
import { AgentSpendRow } from '../models';
import { formatKpiValue, formatUsd } from '../releases/release-ledger.util';
import { DEMO_PERIOD } from '../services/admin-cost-state.service';
import { AgentSpendService } from '../services/agent-spend.service';
import { AgentSort, AgentSortColumn, dailyPoints, isSingleAgent, rowDetail, rowKey, rowName, sortRows } from './agent-spend.util';

const COLUMNS: ReadonlyArray<{ id: AgentSortColumn; label: string }> = [
  { id: 'turns', label: 'Turns' },
  { id: 'cost', label: 'Cost' },
  { id: 'costPerTurn', label: 'Cost / turn' },
  { id: 'wastedUsd', label: 'Waste' },
  { id: 'wastePerTurn', label: 'Waste / turn' },
  { id: 'toolErrorRate', label: 'Tool errors' },
];

/**
 * Spend per Agent for the selected month
 * (docs/specs/turn-spend-guard-and-admin-cost-views.md §5.2). The rows add up to
 * the month's total, so what ran under no Agent is a row too. Opening a row shows
 * its daily cost.
 */
@Component({
  selector: 'app-agents-tab',
  imports: [NgIcon, CostTrendsChartComponent],
  providers: [provideIcons({ heroChevronDown, heroChevronRight, heroChevronUp })],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section
      aria-labelledby="agent-spend-heading"
      class="overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-xs dark:border-gray-700 dark:bg-gray-800"
    >
      <div class="border-b border-gray-200 px-6 py-4 dark:border-gray-700">
        <h3 id="agent-spend-heading" class="text-lg/7 font-semibold text-gray-900 dark:text-white">Cost by Agent</h3>
        <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
          @if (spend(); as data) {
            {{ usd(data.totalCost) }} of model usage. Waste is the extra cost of writing context to the prompt cache again before it expired. It includes expected cases, such as switching models.
          } @else {
            Model usage split by the Agent that ran it.
          }
        </p>
      </div>

      @if (isDemo()) {
        <p class="px-6 py-12 text-center text-sm/6 text-gray-600 dark:text-gray-400">The demo month has no Agent figures. Choose a real month.</p>
      } @else if (spend(); as data) {
        @if (!data.namesResolved) {
          <p role="status" class="border-b border-gray-200 px-6 py-3 text-sm/6 text-state-warning-800 dark:border-gray-700 dark:text-state-warning-200">
            Agent names couldn’t be loaded, so ids are shown. Reopen this tab to try again.
          </p>
        }
        @if (rows().length === 0) {
          <p class="px-6 py-12 text-center text-sm/6 text-gray-600 dark:text-gray-400">No model usage recorded for this month.</p>
        } @else {
          <div class="@container overflow-x-auto">
            <table class="min-w-full text-sm/6">
              <caption class="sr-only">Cost by Agent. Open a row for its daily cost.</caption>
              <thead class="bg-gray-50 dark:bg-gray-900/40">
                <tr class="text-xs/5 font-medium text-gray-600 dark:text-gray-300">
                  <th scope="col" class="px-6 py-2 text-left font-medium">Agent</th>
                  @for (column of columns; track column.id) {
                    <th scope="col" class="px-2 py-2 text-right font-medium" [attr.aria-sort]="ariaSort(column.id)">
                      <button
                        type="button"
                        (click)="sortBy(column.id)"
                        class="inline-flex items-center gap-1 rounded-sm whitespace-nowrap hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:hover:text-white"
                      >
                        {{ column.label }}
                        @if (sort().column === column.id) {
                          <ng-icon [name]="sort().descending ? 'heroChevronDown' : 'heroChevronUp'" class="size-3" aria-hidden="true" />
                        }
                      </button>
                    </th>
                  }
                  <th scope="col" class="px-6 py-2 text-right font-medium whitespace-nowrap">Share of cost</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-gray-100 dark:divide-gray-700/60">
                @for (row of rows(); track row.key) {
                  <tr [class]="row.grouped ? 'bg-gray-50/60 dark:bg-gray-900/20' : ''">
                    <th scope="row" class="px-6 py-2 text-left font-normal">
                      <button
                        type="button"
                        (click)="toggle(row.key)"
                        [attr.aria-expanded]="openKey() === row.key"
                        [attr.aria-controls]="openKey() === row.key ? 'agent-spend-daily' : null"
                        class="flex max-w-[12rem] items-start gap-2 sm:max-w-[17rem] @6xl:max-w-[22rem] rounded-sm text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500"
                      >
                        <ng-icon
                          [name]="openKey() === row.key ? 'heroChevronDown' : 'heroChevronRight'"
                          class="mt-1 size-4 shrink-0 text-gray-500 dark:text-gray-400"
                          aria-hidden="true"
                        />
                        <span class="min-w-0">
                          <span class="block truncate font-medium text-gray-900 dark:text-white" [title]="row.name">{{ row.name }}</span>
                          @if (row.detail) {
                            <span class="block truncate text-xs/5 text-gray-600 dark:text-gray-400" [title]="row.detail">{{ row.detail }}</span>
                          }
                        </span>
                      </button>
                    </th>
                    <td class="px-2 py-2 text-right whitespace-nowrap text-gray-900 tabular-nums dark:text-white">{{ row.turns }}</td>
                    <td class="px-2 py-2 text-right font-medium whitespace-nowrap text-gray-900 tabular-nums dark:text-white">{{ row.cost }}</td>
                    <td class="px-2 py-2 text-right whitespace-nowrap text-gray-900 tabular-nums dark:text-white">{{ row.costPerTurn }}</td>
                    <td class="px-2 py-2 text-right whitespace-nowrap text-gray-900 tabular-nums dark:text-white">{{ row.waste }}</td>
                    <td class="px-2 py-2 text-right whitespace-nowrap text-gray-900 tabular-nums dark:text-white">{{ row.wastePerTurn }}</td>
                    <td class="px-2 py-2 text-right whitespace-nowrap text-gray-900 tabular-nums dark:text-white">{{ row.toolErrorRate }}</td>
                    <td class="px-6 py-2 text-right whitespace-nowrap text-gray-900 tabular-nums dark:text-white">{{ row.share }}</td>
                  </tr>
                  @if (openKey() === row.key) {
                    <tr id="agent-spend-daily">
                      <td colspan="8" class="p-0">
                        <!-- As wide as the visible area, not the scrolling table, so a phone shows the whole chart. -->
                        <div class="sticky left-0 w-[100cqw] p-4">
                          <app-cost-trends-chart
                            [data]="openPoints()"
                            [heading]="row.name"
                            description="Daily cost and turns (UTC)."
                            secondaryLabel="Turns"
                            primaryFormat="usd-precise"
                            [showSummary]="false"
                          />
                        </div>
                      </td>
                    </tr>
                  }
                }
              </tbody>
            </table>
          </div>
          <p class="border-t border-gray-200 px-6 py-3 text-xs/5 text-gray-600 dark:border-gray-700 dark:text-gray-400">
            — means there isn’t enough usage to give a figure, or that it doesn’t apply. Tool errors need at least 20 tool calls.
          </p>
        }
      } @else if (failed()) {
        <div role="alert" class="px-6 py-8 text-center text-sm/6 text-gray-700 dark:text-gray-300">
          <p>Cost by Agent couldn’t be loaded.</p>
          <button
            type="button"
            (click)="retry()"
            class="mt-2 rounded-sm font-medium text-primary-accessible hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-accessible-dark"
          >
            Try again
          </button>
        </div>
      } @else {
        <p role="status" class="sr-only">Loading cost by Agent</p>
        <div aria-hidden="true" class="divide-y divide-gray-100 dark:divide-gray-700/60">
          @for (line of skeleton; track line) {
            <div class="flex animate-pulse items-center justify-between px-6 py-3.5 motion-reduce:animate-none">
              <div class="space-y-2">
                <div class="h-3.5 w-48 rounded-sm bg-gray-200 dark:bg-gray-700"></div>
                <div class="h-3 w-32 rounded-sm bg-gray-100 dark:bg-gray-700/60"></div>
              </div>
              <div class="h-3.5 w-1/3 rounded-sm bg-gray-100 dark:bg-gray-700/60"></div>
            </div>
          }
        </div>
      }
    </section>
  `,
})
export class AgentsTabComponent {
  private readonly service = inject(AgentSpendService);

  /** `YYYY-MM`, the page's selected month. */
  readonly period = input.required<string>();

  protected readonly columns = COLUMNS;
  protected readonly skeleton = [1, 2, 3, 4, 5];
  protected readonly usd = formatUsd;
  protected readonly sort = signal<AgentSort>({ column: 'cost', descending: true });
  protected readonly openKey = signal<string | null>(null);

  /** The selector's sample month exists only in the browser, so there is nothing to ask the server for. */
  protected readonly isDemo = computed(() => this.period() === DEMO_PERIOD);
  protected readonly spend = computed(() =>
    !this.isDemo() && this.service.spend.hasValue() ? this.service.spend.value() : undefined,
  );
  protected readonly failed = computed(() => this.service.spend.status() === 'error');

  protected readonly rows = computed(() => sortRows(this.spend()?.rows ?? [], this.sort()).map(toView));

  protected readonly openPoints = computed(() => {
    const data = this.spend();
    const row = data?.rows.find(r => rowKey(r) === this.openKey());
    return data && row ? dailyPoints(row, data) : [];
  });

  constructor() {
    effect(() => {
      const period = this.period();
      untracked(() => {
        this.openKey.set(null);
        if (period !== DEMO_PERIOD) this.service.show(period);
      });
    });
  }

  protected toggle(key: string): void {
    this.openKey.update(open => (open === key ? null : key));
  }

  protected sortBy(column: AgentSortColumn): void {
    this.sort.update(current => ({ column, descending: current.column === column ? !current.descending : true }));
  }

  protected ariaSort(column: AgentSortColumn): 'ascending' | 'descending' | null {
    if (this.sort().column !== column) return null;
    return this.sort().descending ? 'descending' : 'ascending';
  }

  protected retry(): void {
    this.service.show(this.period());
  }
}

function toView(row: AgentSpendRow) {
  return {
    key: rowKey(row),
    grouped: !isSingleAgent(row),
    name: rowName(row),
    detail: rowDetail(row),
    turns: row.turns.toLocaleString('en-US'),
    cost: formatUsd(row.cost),
    costPerTurn: formatKpiValue(row.kpis['costPerTurn']?.value, 'usd'),
    waste: formatUsd(row.wastedUsd),
    wastePerTurn: formatKpiValue(row.kpis['wastePerTurn']?.value, 'usd'),
    toolErrorRate: formatKpiValue(row.kpis['toolErrorRate']?.value, 'percent'),
    share: formatKpiValue(row.costShare, 'percent'),
  };
}
