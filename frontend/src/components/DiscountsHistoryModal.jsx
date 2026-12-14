import React, { useEffect, useState, useRef } from 'react';
import {
  X,
  Percent,
  Calendar,
  TrendingUp,
  Award,
  Tag
} from 'lucide-react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid
} from 'recharts';
import { fetchDiscountsHistory } from '../services/api';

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

export default function DiscountsHistoryModal({ initialYear = 'all', onClose, onSelectTicket }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [selectedYear, setSelectedYear] = useState(initialYear || 'all');
  const [selectedMonth, setSelectedMonth] = useState('all');
  const [chartMode, setChartMode] = useState('month'); // 'month' | 'year'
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
    fetchDiscountsHistory()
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

  const byYear = data?.by_year || [];
  const byMonth = data?.by_month || [];
  const allHistory = data?.history || [];

  const filteredMonths = selectedYear === 'all'
    ? byMonth
    : byMonth.filter((m) => m.year === selectedYear);

  const filteredTickets = allHistory.filter((item) => {
    if (selectedYear !== 'all' && item.year !== selectedYear) return false;
    if (selectedMonth !== 'all' && item.month !== selectedMonth) return false;
    return true;
  });

  const filteredTotal = filteredTickets.reduce((acc, item) => acc + (item.discount || 0), 0);
  const filteredAvg = filteredTickets.length > 0 ? filteredTotal / filteredTickets.length : 0;

  const bestFilteredMonth = filteredMonths.length > 0
    ? filteredMonths.reduce((best, cur) => (cur.amount > best.amount ? cur : best), filteredMonths[0])
    : null;

  const chartData = chartMode === 'year'
    ? [...byYear].reverse().map((y) => ({
        label: y.year,
        fullLabel: `Année ${y.year}`,
        amount: y.amount,
        tickets_count: y.tickets_count
      }))
    : filteredMonths.map((m) => ({
        label: formatMonthLabel(m.month, true),
        fullLabel: formatMonthLabel(m.month, false),
        amount: m.amount,
        tickets_count: m.tickets_count
      }));

  return (
    <dialog
      ref={dialogRef}
      onClick={handleBackdropClick}
      className="fixed inset-0 z-50 m-auto max-w-3xl w-full p-0 bg-transparent backdrop:bg-slate-900/60 backdrop:backdrop-blur-sm rounded-2xl shadow-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150"
      aria-labelledby="discounts-history-title"
    >
      <div className="bg-white rounded-2xl overflow-hidden flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="bg-slate-900 text-white px-6 py-4 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-emerald-500/20 border border-emerald-400/30 flex items-center justify-center text-emerald-400">
              <Percent className="w-5 h-5" />
            </div>
            <div>
              <h2 id="discounts-history-title" className="font-bold text-lg text-white">
                Historique des Économies & Promos
              </h2>
              <p className="text-xs text-slate-400">
                Réductions immédiates par année et par mois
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
              Chargement de l'historique des économies...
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
                  <Calendar className="w-3.5 h-3.5 text-emerald-600" />
                  Année :
                </span>
                <button
                  type="button"
                  onClick={() => handleSelectYear('all')}
                  className={`px-3 py-1.5 rounded-xl text-xs font-semibold border transition ${
                    selectedYear === 'all'
                      ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                      : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                  }`}
                >
                  Toutes les années ({(data?.summary?.total_discounts ?? 0).toFixed(2)} €)
                </button>
                {byYear.map((yr) => (
                  <button
                    key={yr.year}
                    type="button"
                    onClick={() => handleSelectYear(yr.year)}
                    className={`px-3 py-1.5 rounded-xl text-xs font-semibold border transition ${
                      selectedYear === yr.year
                        ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                        : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                    }`}
                  >
                    {yr.year} ({yr.amount.toFixed(2)} €)
                  </button>
                ))}
              </div>

              {/* Dynamic KPI Strip */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="bg-emerald-50/70 border border-emerald-200/80 rounded-xl p-3.5">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-emerald-800 mb-1">
                    <span>Économies réalisées</span>
                    <Percent className="w-3.5 h-3.5 text-emerald-600" />
                  </div>
                  <div className="text-2xl font-black text-emerald-600">
                    {filteredTotal.toFixed(2)} €
                  </div>
                  <p className="text-[11px] text-emerald-700/80 mt-0.5">
                    {filteredTickets.length} ticket(s) avec remise
                  </p>
                </div>

                <div className="bg-slate-50 border border-slate-200/80 rounded-xl p-3.5">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-slate-600 mb-1">
                    <span>Remise moyenne</span>
                    <TrendingUp className="w-3.5 h-3.5 text-slate-500" />
                  </div>
                  <div className="text-2xl font-black text-slate-900">
                    {filteredAvg.toFixed(2)} €
                  </div>
                  <p className="text-[11px] text-slate-500 mt-0.5">
                    Par ticket remisé
                  </p>
                </div>

                <div className="bg-teal-50/70 border border-teal-200/80 rounded-xl p-3.5">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-teal-800 mb-1">
                    <span>Meilleur mois</span>
                    <Award className="w-3.5 h-3.5 text-teal-600" />
                  </div>
                  <div className="text-lg font-black text-teal-700 leading-tight mt-0.5">
                    {bestFilteredMonth ? formatMonthLabel(bestFilteredMonth.month) : '-'}
                  </div>
                  <p className="text-[11px] text-teal-700/80 mt-1">
                    {bestFilteredMonth
                      ? `${bestFilteredMonth.amount.toFixed(2)} € (${bestFilteredMonth.tickets_count} ticket(s))`
                      : 'Aucune donnée'}
                  </p>
                </div>
              </div>

              {/* Bar Chart with Month / Year Toggle */}
              {chartData.length > 0 && (
                <div className="bg-slate-50 border border-slate-200 rounded-xl p-4">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-3">
                    <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
                      <TrendingUp className="w-3.5 h-3.5 text-emerald-600" />
                      Évolution des remises (€)
                    </h3>
                    <div className="flex items-center gap-1 bg-slate-200/70 p-0.5 rounded-lg self-start sm:self-auto">
                      <button
                        type="button"
                        onClick={() => setChartMode('month')}
                        className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition ${
                          chartMode === 'month'
                            ? 'bg-white text-emerald-700 shadow-xs'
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
                            ? 'bg-white text-emerald-700 shadow-xs'
                            : 'text-slate-600 hover:text-slate-900'
                        }`}
                      >
                        Par année
                      </button>
                    </div>
                  </div>
                  <div className="h-52 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={chartData} margin={{ top: 10, right: 16, left: -10, bottom: 0 }}>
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
                                    Économies : {d.amount.toFixed(2)} €
                                  </p>
                                  <p className="text-slate-400 text-[10px]">
                                    {d.tickets_count} ticket(s) avec remise
                                  </p>
                                </div>
                              );
                            }
                            return null;
                          }}
                        />
                        <Bar dataKey="amount" fill="#10b981" radius={[6, 6, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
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
                        className="text-[11px] font-semibold text-emerald-700 hover:text-emerald-900 underline"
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
                              ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                              : 'bg-slate-50 hover:bg-emerald-50/70 border-slate-200 hover:border-emerald-300 text-slate-800'
                          }`}
                        >
                          <div className={`text-[11px] font-semibold truncate ${active ? 'text-emerald-100' : 'text-slate-500'}`}>
                            {formatMonthLabel(m.month, true)}
                          </div>
                          <div className={`text-sm font-black ${active ? 'text-white' : 'text-emerald-700'}`}>
                            {m.amount.toFixed(2)} €
                          </div>
                          <div className={`text-[10px] ${active ? 'text-emerald-100' : 'text-slate-400'}`}>
                            {m.tickets_count} ticket(s)
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Detailed Tickets Table */}
              <div>
                <h3 className="text-xs font-semibold text-slate-700 uppercase tracking-wider mb-2.5">
                  {selectedMonth !== 'all'
                    ? `Tickets avec remises — ${formatMonthLabel(selectedMonth)} (${filteredTickets.length})`
                    : selectedYear !== 'all'
                    ? `Tickets avec remises — ${selectedYear} (${filteredTickets.length})`
                    : `Tickets avec remises (${filteredTickets.length})`}
                </h3>

                {filteredTickets.length > 0 ? (
                  <div className="border border-slate-200 rounded-xl overflow-hidden">
                    <table className="w-full text-left text-xs text-slate-600">
                      <thead className="bg-slate-100 text-slate-700 font-semibold border-b border-slate-200">
                        <tr>
                          <th className="py-2.5 px-3">Date</th>
                          <th className="py-2.5 px-3">Détails des réductions & Magasin</th>
                          <th className="py-2.5 px-3 text-right">Remise</th>
                          <th className="py-2.5 px-3 text-right">Ticket</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {filteredTickets.map((item) => (
                          <tr key={item.ticket_id} className="hover:bg-slate-50 transition align-top">
                            <td className="py-2.5 px-3 font-medium text-slate-800 whitespace-nowrap">
                              {formatDateFr(item.date)}
                            </td>
                            <td className="py-2.5 px-3">
                              <div className="font-medium text-slate-700 truncate max-w-[260px]">
                                {item.store_name}
                              </div>
                              {item.details && item.details.length > 0 && (
                                <div className="flex flex-wrap gap-1 mt-1">
                                  {item.details.map((det, dIdx) => (
                                    <span
                                      key={dIdx}
                                      className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200/70 text-[10px] font-medium"
                                    >
                                      <Tag className="w-2.5 h-2.5 shrink-0" />
                                      <span className="truncate max-w-[180px]">{det.label}</span>
                                      <span className="font-bold">-{det.amount.toFixed(2)}€</span>
                                    </span>
                                  ))}
                                </div>
                              )}
                            </td>
                            <td className="py-2.5 px-3 text-right whitespace-nowrap">
                              <span className="inline-flex items-center px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 font-bold text-[11px]">
                                -{item.discount.toFixed(2)} €
                              </span>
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
                    Aucun ticket avec remise sur cette sélection.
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
