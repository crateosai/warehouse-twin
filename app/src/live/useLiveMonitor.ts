import { useEffect, useMemo, useRef, useState } from 'react'
import type { LiveFacility, LiveHistory } from '../contracts/live'
import { HttpLiveSource, LiveRequestError } from '../datasource/LiveSource'
import { liveCut, monitorLive, startingLiveView, type LiveCut } from './session'

interface HistoricalView { cut: LiveCut; facility: LiveFacility }

export function useLiveMonitor(site: string) {
  const [token, setToken] = useState('')
  const [view, setView] = useState(startingLiveView)
  const [now, setNow] = useState(Date.now)
  const [historical, setHistorical] = useState<HistoricalView | null>(null)
  const [returning, setReturning] = useState(false)
  const [historyPage, setHistoryPage] = useState<LiveHistory | null>(null)
  const [seekMessage, setSeekMessage] = useState('')
  const [loginMessage, setLoginMessage] = useState('')
  const [seeking, setSeeking] = useState(false)
  const feedRequest = useRef<AbortController>()
  const seekRequest = useRef<AbortController>()
  const historyRequest = useRef<AbortController>()
  const source = useMemo(() => token ? new HttpLiveSource(site, token) : null, [site, token])

  const endSession = (message = '') => {
    feedRequest.current?.abort()
    seekRequest.current?.abort()
    historyRequest.current?.abort()
    setToken('')
    setView(startingLiveView)
    setHistorical(null)
    setHistoryPage(null)
    setReturning(false)
    setSeeking(false)
    setSeekMessage('')
    setLoginMessage(message)
  }

  useEffect(() => {
    if (!source) return
    const request = new AbortController()
    feedRequest.current = request
    const timer = setInterval(() => setNow(Date.now()), 1000)
    void monitorLive(source, request.signal, setView)
    return () => {
      request.abort()
      seekRequest.current?.abort()
      historyRequest.current?.abort()
      clearInterval(timer)
    }
  }, [source])

  useEffect(() => {
    if (view.connection === 'authorization-required') endSession('Reader authorization expired or was declined.')
    if (returning && view.connection === 'connected') {
      setHistorical(null)
      setReturning(false)
      setSeekMessage('')
    }
  }, [returning, view.connection])

  const active = view.cut && view.facility ? { cut: view.cut, facility: view.facility } : null

  const loadReceipts = async ({ cut }: HistoricalView) => {
    if (!source) return
    historyRequest.current?.abort()
    const controller = new AbortController()
    historyRequest.current = controller
    try {
      const page = await source.history(controller.signal, cut.cursor, 20)
      if (!controller.signal.aborted) setHistoryPage(page)
    } catch (error) {
      if (controller.signal.aborted) return
      if (error instanceof LiveRequestError && (error.status === 401 || error.status === 403)) endSession('Reader authorization expired or was declined.')
      else setSeekMessage('Recent receipts are unavailable.')
    }
  }

  const seek = async (sequence: number) => {
    if (!historical || !source) return
    seekRequest.current?.abort()
    const controller = new AbortController()
    seekRequest.current = controller
    setSeeking(true)
    setSeekMessage('')
    try {
      const snapshot = await source.snapshot(controller.signal, { ...historical.cut.cursor, sequence })
      if (!controller.signal.aborted) setHistorical({ ...historical, cut: liveCut(snapshot, historical.facility) })
    } catch (error) {
      if (controller.signal.aborted) return
      if (error instanceof LiveRequestError && (error.status === 401 || error.status === 403)) endSession('Reader authorization expired or was declined.')
      else if (error instanceof LiveRequestError && (error.status === 409 || error.status === 410)) {
        setSeekMessage('This receipt has aged out or the facility was reset. Return to live for the current view.')
      } else setSeekMessage('Could not load this receipt. Try again or return to live.')
    } finally {
      if (!controller.signal.aborted) setSeeking(false)
    }
  }

  const pause = () => {
    if (!active) return
    setHistorical(active)
    setHistoryPage(null)
    setSeekMessage('')
    void loadReceipts(active)
  }

  const returnToLive = () => {
    seekRequest.current?.abort()
    historyRequest.current?.abort()
    setSeeking(false)
    setReturning(true)
    setSeekMessage('')
  }

  const connect = (credential: string) => {
    if (!credential.trim()) return
    setToken(credential.trim())
    setLoginMessage('')
    setNow(Date.now())
  }

  return {
    authorized: Boolean(token), view, now, historical, active, returning, historyPage, seekMessage,
    loginMessage, seeking, connect, disconnect: endSession, pause, seek, returnToLive,
  }
}
