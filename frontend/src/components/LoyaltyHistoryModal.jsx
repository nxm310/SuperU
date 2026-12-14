import React, { useEffect, useState, useRef } from 'react';
import {
  X,
  Sparkles,
  TrendingUp,
  ArrowUpRight,
  ArrowDownRight,
  Wallet,
  Calendar,
  Tag
} from 'lucide-react';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid
} from 'recharts';
import { fetchLoyaltyHistory } from '../services/api';

const SHORT_MONTHS_FR = [
  'Janv.', 'Fév.', 'Mars', 'Avr.', 'Mai', 'Juin',
  'Juil.', 'Août', 'Sept.', 'Oct.', 'Nov.', 'Déc.'
];

const FULL_MONTHS_FR = [
  'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin',
  'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre'
];

function formatDateFr(dateStr, options) {
  if (!dateStr) return '-';
  const normalized = String(dateStr).replace(' ', 'T');
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return String(dateStr);
  return d.toLocaleDateString('fr-FR', options);
}

function formatMonthLabel(ym, short = false) {
  if (!ym || typeof ym !== 'string' || !ym.includes('-')) return ym || '-';
  const [year, monthStr] = ym.split('-');
  const idx = parseInt(monthStr, 10) - 1;
  if (Number.isNaN(idx) || idx < 0 || idx > 11) return ym;
  const list = short ? SHORT_MONTHS_FR : FULL_MONTHS_FR;
  return `${list[idx]} ${year}`;
}

export default function LoyaltyHistoryModal({ initialYear = 'all', onClose, onSelectTicket }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [selectedYear, setSelectedYear] = useState(initialYear || 'all');
  const [selectedMonth, setSelectedMonth] = useState('all');
  const [chartMode, setChartMode] = useState('balance'); // 'balance' | 'month' | 'year'
  const [filter, setFilter] = useState('all'); // 'all' | 'earned' | 'used'
  const dialogRef = useRef(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) {
      dialog.showModal();
    }

    const handleKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  useEffect(() => {
    setLoading(true);
    fetchLoyaltyHistory()
      .then((res) => {
        setData(res);
        setLoading(false);
      })
      .catch((err) => {
        setError(err.message);
        setLoading(false);
      });
  }, []);

  const handleBackdropClick = (e) => {
    if (e.target === dialogRef.current) onClose();
  };

  const handleSelectYear = (yr) => {
    setSelectedYear(yr);
    setSelectedMonth('all');
  };

  const summary = data?.summary;
  const byYear = data?.by_year || [];
  const byMonth = data?.by_month || [];
  const balanceCurve = data?.balance_curve || [];
  const historyItems = data?.history || [];

  const filteredMonths = selectedYear === 'all'
    ? byMonth
    : byMonth.filter((m) => m.year === selectedYear);

  const filteredBalanceCurve = balanceCurve
    .filter((item) => {
      if (selectedYear !== 'all' && item.year !== selectedYear) return false;
      if (selectedMonth !== 'all' && item.month !== selectedMonth) return false;
      return true;
    })
    .map((item) => ({
      date: formatDateFr(item.date, { day: '2-digit', month: '2-digit' }),
      fullDate: formatDateFr(item.date),
      balance: item.balance,
      earned: item.earned,
      used: item.used,
      store: item.store_name
    }));

  const barChartData = chartMode === 'year'
    ? [...byYear].reverse().map((y) => ({
        label: y.year,
        fullLabel: `Année ${y.year}`,
        earned: y.earned,
        used: y.used,
        gains_count: y.gains_count,
        uses_count: y.uses_count
      }))
    : filteredMonths.map((m) => ({
        label: formatMonthLabel(m.month, true),
        fullLabel: formatMonthLabel(m.month, false),
        earned: m.earned,
        used: m.used,
        gains_count: m.gains_count,
        uses_count: m.uses_count
      }));

  const periodMovements = historyItems.filter((item) => {
    if (selectedYear !== 'all' && item.year !== selectedYear) return false;
    if (selectedMonth !== 'all' && item.month !== selectedMonth) return false;
    return true;
  });

  const periodEarned = periodMovements.reduce((acc, item) => acc + (item.earned || 0), 0);
  const periodUsed = periodMovements.reduce((acc, item) => acc + (item.used || 0), 0);
  const periodGainsCount = periodMovements.filter((item) => item.earned > 0).length;
  const periodUsesCount = periodMovements.filter((item) => item.used > 0).length;

  const filteredHistory = periodMovements.filter((item) => {
    if (filter === 'earned') return item.earned > 0;
    if (filter === 'used') return item.used > 0;
    return true;
  });

  return (
    <dialog
      ref={dialogRef}
      onClick={handleBackdropClick}
      className="fixed inset-0 z-50 m-auto max-w-3xl w-full p-0 bg-transparent backdrop:bg-slate-900/60 backdrop:backdrop-blur-sm rounded-2xl shadow-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150"
      aria-labelledby="loyalty-history-title"
    >
      <div className="bg-white rounded-2xl overflow-hidden flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="bg-slate-900 text-white px-6 py-4 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-indigo-500/20 border border-indigo-400/30 flex items-center justify-center text-indigo-300">
              <Sparkles className="w-5 h-5" />
            </div>
            <div>
              <h2 id="loyalty-history-title" className="font-bold text-lg text-white">
                Historique Carte U
              </h2>
              <p className="text-xs text-slate-400">
                Solde synchronisé depuis votre dernier ticket & historique par année / mois
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition"
            aria-label="Fermer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Content */}
        <div className="p-6 overflow-y-auto space-y-5">
          {loading ? (
            <div className="py-12 text-center text-slate-400 text-sm">
              Chargement de l'historique Carte U...
            </div>
          ) : error ? (
            <div className="py-8 text-center text-red-500 text-sm">
              {error}
            </div>
          ) : (
            <>
              {/* Year Filter Bar */}
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-semibold text-slate-500 flex items-center gap-1 mr-1">
                  <Calendar className="w-3.5 h-3.5 text-indigo-600" />
                  Année :
                </span>
                <button
                  type="button"
                  onClick={() => handleSelectYear('all')}
                  className={`px-3 py-1.5 rounded-xl text-xs font-semibold border transition ${
                    selectedYear === 'all'
                      ? 'bg-indigo-600 text-white border-indigo-600 shadow-xs'
                      : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                  }`}
                >
                  Toutes les années (+{(summary?.total_earned ?? 0).toFixed(2)} €)
                </button>
                {byYear.map((yr) => (
                  <button
                    key={yr.year}
                    type="button"
                    onClick={() => handleSelectYear(yr.year)}
                    className={`px-3 py-1.5 rounded-xl text-xs font-semibold border transition ${
                      selectedYear === yr.year
                        ? 'bg-indigo-600 text-white border-indigo-600 shadow-xs'
                        : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                    }`}
                  >
                    {yr.year} (+{yr.earned.toFixed(2)} €)
                  </button>
                ))}
              </div>

              {/* Summary KPI Cards */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="bg-indigo-50/70 border border-indigo-200/80 rounded-xl p-3.5">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-indigo-700 mb-1">
                    <span>Solde actuel Carte U</span>
                    <Wallet className="w-3.5 h-3.5 text-indigo-500" />
                  </div>
                  <div className="text-2xl font-black text-indigo-600">
                    {(summary?.current_balance ?? 0).toFixed(2)} €
                  </div>
                  <p className="text-[11px] text-indigo-700/80 mt-0.5 flex items-center gap-1">
                    <Calendar className="w-3 h-3 shrink-0" />
                    {summary?.current_balance_date
                      ? `Synchronisé au ${formatDateFr(summary.current_balance_date)}`
                      : 'Aucun ticket'}
                  </p>
                </div>

                <div className="bg-emerald-50/70 border border-emerald-200/80 rounded-xl p-3.5">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-emerald-700 mb-1">
                    <span>Total cagnotté</span>
                    <ArrowUpRight className="w-3.5 h-3.5 text-emerald-600" />
                  </div>
                  <div className="text-2xl font-black text-emerald-600">
                    +{periodEarned.toFixed(2)} €
                  </div>
                  <p className="text-[11px] text-emerald-700/80 mt-0.5">
                    {periodGainsCount} ticket(s) gagnant(s)
                  </p>
                </div>

                <div className="bg-amber-50/70 border border-amber-200/80 rounded-xl p-3.5">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-amber-800 mb-1">
                    <span>Total utilisé</span>
                    <ArrowDownRight className="w-3.5 h-3.5 text-amber-600" />
                  </div>
                  <div className="text-2xl font-black text-amber-600">
                    -{periodUsed.toFixed(2)} €
                  </div>
                  <p className="text-[11px] text-amber-700/80 mt-0.5">
                    {periodUsesCount} utilisation(s)
                  </p>
                </div>
              </div>

              {/* Chart Section with Balance / Month / Year Toggle */}
              {(filteredBalanceCurve.length > 0 || barChartData.length > 0) && (
                <div className="bg-slate-50 border border-slate-200 rounded-xl p-4">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-3">
                    <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
                      <TrendingUp className="w-3.5 h-3.5 text-indigo-600" />
                      {chartMode === 'balance'
                        ? 'Évolution du solde Carte U (€)'
                        : chartMode === 'year'
                        ? 'Gains Carte U par année (€)'
                        : 'Gains Carte U par mois (€)'}
                    </h3>

                    <div className="flex items-center gap-1 bg-slate-200/70 p-0.5 rounded-lg self-start sm:self-auto">
                      <button
                        type="button"
                        onClick={() => setChartMode('balance')}
                        className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition ${
                          chartMode === 'balance'
                            ? 'bg-white text-indigo-700 shadow-xs'
                            : 'text-slate-600 hover:text-slate-900'
                        }`}
                      >
                        Solde
                      </button>
                      <button
                        type="button"
                        onClick={() => setChartMode('month')}
                        className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition ${
                          chartMode === 'month'
                            ? 'bg-white text-indigo-700 shadow-xs'
                            : 'text-slate-600 hover:text-slate-900'
                        }`}
                      >
                        Par mois
                      </button>
                      <button
                        type="button"
                        onClick={() => setChartMode('year')}
                        className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition ${
                          chartMode === 'year'
                            ? 'bg-white text-indigo-700 shadow-xs'
                            : 'text-slate-600 hover:text-slate-900'
                        }`}
                      >
                        Par année
                      </button>
                    </div>
                  </div>

                  <div className="h-52 w-full">
                    {chartMode === 'balance' ? (
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart data={filteredBalanceCurve} margin={{ top: 10, right: 16, left: -10, bottom: 0 }}>
                          <defs>
                            <linearGradient id="loyaltyGradient" x1="0" y1="0" x2="0" y2="1">
                              <stop offset="5%" stopColor="#4f46e5" stopOpacity={0.25} />
                              <stop offset="95%" stopColor="#4f46e5" stopOpacity={0.02} />
                            </linearGradient>
                          </defs>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                          <XAxis
                            dataKey="date"
                            tick={{ fontSize: 10, fill: '#64748b' }}
                            stroke="#cbd5e1"
                            minTickGap={24}
                          />
                          <YAxis
                            tick={{ fontSize: 11, fill: '#64748b' }}
                            stroke="#cbd5e1"
                            tickFormatter={(v) => `${v.toFixed(0)}€`}
                          />
                          <Tooltip
                            content={({ active, payload }) => {
                              if (active && payload && payload.length) {
                                const d = payload[0].payload;
                                return (
                                  <div className="bg-slate-900 text-white text-xs p-2.5 rounded-lg shadow-lg border border-slate-700 space-y-1">
                                    <p className="font-semibold text-slate-200">{d.fullDate}</p>
                                    <p className="text-indigo-300 font-bold">
                                      Solde : {d.balance.toFixed(2)} €
                                    </p>
                                    {d.earned > 0 && (
                                      <p className="text-emerald-400 font-semibold text-[11px]">
                                        +{d.earned.toFixed(2)} € gagnés
                                      </p>
                                    )}
                                    {d.used > 0 && (
                                      <p className="text-amber-400 font-semibold text-[11px]">
                                        -{d.used.toFixed(2)} € utilisés
                                      </p>
                                    )}
                                    <p className="text-slate-400 text-[10px]">{d.store}</p>
                                  </div>
                                );
                              }
                              return null;
                            }}
                          />
                          <Area
                            type="monotone"
                            dataKey="balance"
                            stroke="#4f46e5"
                            strokeWidth={2}
                            fill="url(#loyaltyGradient)"
                            dot={false}
                            activeDot={{ r: 5, fill: '#4338ca' }}
                          />
                        </AreaChart>
                      </ResponsiveContainer>
                    ) : (
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={barChartData} margin={{ top: 10, right: 16, left: -10, bottom: 0 }}>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                          <XAxis
                            dataKey="label"
                            tick={{ fontSize: 10, fill: '#64748b' }}
                            stroke="#cbd5e1"
                            minTickGap={16}
                          />
                          <YAxis
                            tick={{ fontSize: 11, fill: '#64748b' }}
                            stroke="#cbd5e1"
                            tickFormatter={(v) => `${v}€`}
                          />
                          <Tooltip
                            content={({ active, payload }) => {
                              if (active && payload && payload.length) {
                                const d = payload[0].payload;
                                return (
                                  <div className="bg-slate-900 text-white text-xs p-2.5 rounded-lg shadow-lg border border-slate-700 space-y-1">
                                    <p className="font-semibold text-slate-200">{d.fullLabel}</p>
                                    <p className="text-emerald-400 font-bold">
                                      +{d.earned.toFixed(2)} € gagnés ({d.gains_count} ticket(s))
                                    </p>
                                    {d.used > 0 && (
                                      <p className="text-amber-400 font-semibold text-[11px]">
                                        -{d.used.toFixed(2)} € utilisés ({d.uses_count} fois)
                                      </p>
                                    )}
                                  </div>
                                );
                              }
                              return null;
                            }}
                          />
                          <Bar dataKey="earned" fill="#4f46e5" radius={[6, 6, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    )}
                  </div>
                </div>
              )}

              {/* Monthly Breakdown Selector */}
              {filteredMonths.length > 0 && (
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wider">
                      Détail par mois ({filteredMonths.length})
                    </h3>
                    {selectedMonth !== 'all' && (
                      <button
                        type="button"
                        onClick={() => setSelectedMonth('all')}
                        className="text-[11px] font-semibold text-indigo-700 hover:text-indigo-900 underline"
                      >
                        Tous les mois
                      </button>
                    )}
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 max-h-40 overflow-y-auto pr-1">
                    {[...filteredMonths].reverse().map((m) => {
                      const active = selectedMonth === m.month;
                      return (
                        <button
                          key={m.month}
                          type="button"
                          onClick={() => setSelectedMonth(active ? 'all' : m.month)}
                          className={`text-left p-2.5 rounded-xl border transition ${
                            active
                              ? 'bg-indigo-600 text-white border-indigo-600 shadow-xs'
                              : 'bg-slate-50 hover:bg-indigo-50/70 border-slate-200 hover:border-indigo-300 text-slate-800'
                          }`}
                        >
                          <div className={`text-[11px] font-semibold truncate ${active ? 'text-indigo-100' : 'text-slate-500'}`}>
                            {formatMonthLabel(m.month, true)}
                          </div>
                          <div className={`text-sm font-black ${active ? 'text-white' : 'text-indigo-700'}`}>
                            +{m.earned.toFixed(2)} €
                          </div>
                          <div className={`text-[10px] ${active ? 'text-indigo-100' : 'text-slate-400'}`}>
                            {m.gains_count} gain(s){m.used > 0 ? ` • -${m.used.toFixed(2)}€` : ''}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Movements History Table */}
              <div>
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-3">
                  <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wider">
                    {selectedMonth !== 'all'
                      ? `Mouvements — ${formatMonthLabel(selectedMonth)} (${filteredHistory.length})`
                      : selectedYear !== 'all'
                      ? `Mouvements — ${selectedYear} (${filteredHistory.length})`
                      : `Détail des mouvements (${filteredHistory.length})`}
                  </h3>

                  {/* Filter Pills */}
                  <div className="flex items-center gap-1 bg-slate-100 p-1 rounded-lg border border-slate-200 self-start sm:self-auto">
                    <button
                      type="button"
                      onClick={() => setFilter('all')}
                      className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition ${
                        filter === 'all'
                          ? 'bg-white text-slate-900 shadow-xs'
                          : 'text-slate-600 hover:text-slate-900'
                      }`}
                    >
                      Tous ({periodMovements.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setFilter('earned')}
                      className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition ${
                        filter === 'earned'
                          ? 'bg-white text-emerald-700 shadow-xs'
                          : 'text-slate-600 hover:text-slate-900'
                      }`}
                    >
                      Gains (+)
                    </button>
                    <button
                      type="button"
                      onClick={() => setFilter('used')}
                      className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition ${
                        filter === 'used'
                          ? 'bg-white text-amber-700 shadow-xs'
                          : 'text-slate-600 hover:text-slate-900'
                      }`}
                    >
                      Utilisations (-)
                    </button>
                  </div>
                </div>

                {filteredHistory.length > 0 ? (
                  <div className="border border-slate-200 rounded-xl overflow-hidden">
                    <table className="w-full text-left text-xs text-slate-600">
                      <thead className="bg-slate-100 text-slate-700 font-semibold border-b border-slate-200">
                        <tr>
                          <th className="py-2.5 px-3">Date</th>
                          <th className="py-2.5 px-3">Détails & Magasin</th>
                          <th className="py-2.5 px-3 text-right">Mouvement</th>
                          <th className="py-2.5 px-3 text-right">Solde après</th>
                          <th className="py-2.5 px-3 text-right">Ticket</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {filteredHistory.map((item, idx) => (
                          <tr key={`${item.ticket_id}-${idx}`} className="hover:bg-slate-50 transition align-top">
                            <td className="py-2.5 px-3 font-medium text-slate-800 whitespace-nowrap">
                              {formatDateFr(item.date)}
                            </td>
                            <td className="py-2.5 px-3">
                              <div className="font-medium text-slate-700 truncate max-w-[230px]">
                                {item.store_name}
                              </div>
                              {item.details && item.details.length > 0 && (
                                <div className="flex flex-wrap gap-1 mt-1">
                                  {item.details.map((det, dIdx) => (
                                    <span
                                      key={dIdx}
                                      className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700 border border-indigo-100 text-[10px] font-medium"
                                    >
                                      <Tag className="w-2.5 h-2.5 shrink-0" />
                                      <span className="truncate max-w-[160px]">{det.label}</span>
                                      <span className="font-bold">+{det.amount.toFixed(2)}€</span>
                                    </span>
                                  ))}
                                </div>
                              )}
                            </td>
                            <td className="py-2.5 px-3 text-right whitespace-nowrap">
                              <div className="flex flex-col items-end gap-1">
                                {item.earned > 0 && (
                                  <span className="inline-flex items-center px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 font-bold text-[11px]">
                                    +{item.earned.toFixed(2)} €
                                  </span>
                                )}
                                {item.used > 0 && (
                                  <span className="inline-flex items-center px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 font-bold text-[11px]">
                                    -{item.used.toFixed(2)} €
                                  </span>
                                )}
                              </div>
                            </td>
                            <td className="py-2.5 px-3 text-right font-bold text-slate-900 whitespace-nowrap">
                              {item.balance_after !== null && item.balance_after !== undefined
                                ? `${item.balance_after.toFixed(2)} €`
                                : '-'}
                            </td>
                            <td className="py-2.5 px-3 text-right whitespace-nowrap">
                              <button
                                type="button"
                                onClick={() => {
                                  onClose();
                                  onSelectTicket(item.ticket_id);
                                }}
                                className="text-sky-600 hover:text-sky-800 font-semibold underline text-[11px]"
                              >
                                Voir ticket
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="border border-slate-200 rounded-xl py-8 text-center text-xs text-slate-400">
                    Aucun mouvement Carte U pour ce filtre.
                  </div>
                )}
              </div>
            </>
          )}
        </div>

        {/* Footer */}
        <div className="px-6 py-3 bg-white border-t border-slate-200 flex justify-end">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 bg-slate-900 text-white rounded-lg hover:bg-slate-800 transition text-xs font-semibold"
          >
            Fermer
          </button>
        </div>
      </div>
    </dialog>
  );
}
