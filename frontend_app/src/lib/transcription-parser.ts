/**
 * Transcription Parser Utility
 * Parses transcriptions with speaker labels, timestamps, and confidence scores
 * into structured, displayable segments
 */

export interface TranscriptionSegment {
  id: string;
  speakerId: string;
  speakerLabel: string;
  speakerColor: string;
  timestamp: string;
  startTime: number; // in seconds
  endTime: number; // in seconds
  text: string;
  confidence?: number;
  isHighConfidence: boolean;
}

export interface TranscriptionSpeaker {
  id: string;
  label: string;
  displayName?: string;
  color: string;
  segmentCount: number;
}

export interface ParsedTranscription {
  segments: Array<TranscriptionSegment>;
  speakers: Array<TranscriptionSpeaker>;
  totalDuration: number;
  isValid: boolean;
}

function extractSegmentEnd(
  text: string,
  startTime: number,
): { text: string; endTime: number } {
  const match = text.match(/\s*\[End:\s*([\d:.]+)\]$/);
  if (!match) return { text, endTime: startTime };
  const endTime = parseTimestamp(match[1]);
  return {
    text: text.replace(match[0], "").trim(),
    endTime:
      Number.isFinite(endTime) && endTime >= startTime ? endTime : startTime,
  };
}

function parseTimedLine(line: string) {
  const match = line.match(/^\s*\[\s*([\d:.]+)\s*\]\s*(.*)/);
  if (!match) return null;
  const timestamp = match[1];
  const startTime = parseTimestamp(timestamp);
  const { text, confidence } = extractConfidence(match[2]);
  return {
    timestamp,
    startTime,
    ...extractSegmentEnd(text, startTime),
    confidence,
  };
}

/**
 * Parse timestamp string (HH:MM:SS.mmm or MM:SS.mmm) to seconds
 */
export function parseTimestamp(timestampStr: string): number {
  try {
    const trimmed = timestampStr.trim();
    if (!trimmed) return 0;

    const parts = trimmed.split(':');
    if (parts.length < 2 || parts.length > 3) return 0;

    let hours = 0;
    let minutes = 0;
    let seconds = 0;

    if (parts.length === 3) {
      // HH:MM:SS.mmm format
      hours = parseInt(parts[0], 10) || 0;
      minutes = parseInt(parts[1], 10) || 0;
      const secondsAndMs = parts[2].split('.');
      seconds = parseInt(secondsAndMs[0], 10) || 0;
      const ms = parseInt(secondsAndMs[1], 10) || 0;
      const result = hours * 3600 + minutes * 60 + seconds + ms / 1000;
      return Number.isFinite(result) ? result : 0;
    } else {
      // MM:SS.mmm format
      minutes = parseInt(parts[0], 10) || 0;
      const secondsAndMs = parts[1].split('.');
      seconds = parseInt(secondsAndMs[0], 10) || 0;
      const ms = parseInt(secondsAndMs[1], 10) || 0;
      const result = minutes * 60 + seconds + ms / 1000;
      return Number.isFinite(result) ? result : 0;
    }
  } catch {
    return 0;
  }
}

/**
 * Format seconds to HH:MM:SS.mmm timestamp string
 */
export function formatTimestamp(seconds: number): string {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const secs = Math.floor(seconds % 60);
  const ms = Math.floor((seconds % 1) * 1000);

  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}.${String(ms).padStart(3, '0')}`;
}

/**
 * Extract confidence score from text (looks for [Confidence: X.XX] pattern)
 */
export function extractConfidence(text: string): { text: string; confidence?: number } {
  const confidenceMatch = text.match(/\[Confidence:\s*([\d.]+)\]/);
  if (confidenceMatch) {
    const confidence = parseFloat(confidenceMatch[1]);
    const cleanText = text.replace(/\s*\[Confidence:\s*[\d.]+\]\s*/, '').trim();
    return { text: cleanText, confidence };
  }
  return { text };
}

/**
 * Generate speaker color based on speaker ID for visual distinction
 */
export function generateSpeakerColor(speakerId: string): string {
  const colors = [
    'bg-blue-500/20 text-blue-700 border-blue-200',      // Blue
    'bg-purple-500/20 text-purple-700 border-purple-200', // Purple
    'bg-pink-500/20 text-pink-700 border-pink-200',       // Pink
    'bg-green-500/20 text-green-700 border-green-200',    // Green
    'bg-orange-500/20 text-orange-700 border-orange-200', // Orange
    'bg-cyan-500/20 text-cyan-700 border-cyan-200',       // Cyan
    'bg-amber-500/20 text-amber-700 border-amber-200',    // Amber
    'bg-red-500/20 text-red-700 border-red-200',          // Red
  ];

  let hash = 0;
  for (let i = 0; i < speakerId.length; i++) {
    hash = ((hash << 5) - hash) + speakerId.charCodeAt(i);
    hash = hash & hash; // Convert to 32bit integer
  }

  return colors[Math.abs(hash) % colors.length];
}

function decodeVttText(value: string): string {
  return value.replace(/&(#(?:x[\da-f]+|\d+)|amp|lt|gt|quot|apos|nbsp);/gi, (entity, code: string) => {
    if (code.startsWith('#')) {
      const numeric = code[1].toLowerCase() === 'x'
        ? Number.parseInt(code.slice(2), 16)
        : Number.parseInt(code.slice(1), 10);
      return Number.isFinite(numeric) && numeric > 0 && numeric <= 0x10ffff
        ? String.fromCodePoint(numeric)
        : entity;
    }
    return ({ amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' } as Record<string, string>)[code.toLowerCase()] ?? entity;
  });
}

function parseVtt(transcriptionText: string): ParsedTranscription {
  const segments: Array<TranscriptionSegment> = [];
  const speakers = new Map<string, TranscriptionSpeaker>();
  const blocks = transcriptionText.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n').split(/\n\s*\n/);
  const cueTiming = /^(\d{2}:)?\d{2}:\d{2}[.,]\d{3}\s+-->\s+((?:\d{2}:)?\d{2}:\d{2}[.,]\d{3})/;
  let totalDuration = 0;
  for (const block of blocks) {
    const lines = block.split('\n').map((line) => line.trim()).filter(Boolean);
    const timingIndex = lines.findIndex((line) => cueTiming.test(line));
    if (timingIndex < 0) continue;
    const timing = lines[timingIndex].match(cueTiming)!;
    const startTimestamp = lines[timingIndex].split('-->')[0].trim().replace(',', '.');
    const endTimestamp = timing[2].replace(',', '.');
    const startTime = parseTimestamp(startTimestamp);
    const endTime = parseTimestamp(endTimestamp);
    totalDuration = Math.max(totalDuration, endTime);
    const payload = lines.slice(timingIndex + 1).join(' ');
    const voice = payload.match(/<v(?:\.[^\s>]+)*(?:\s+([^>]+))?>/i);
    const speakerLabel = voice?.[1] ? decodeVttText(voice[1].trim()) : '';
    const text = decodeVttText(payload.replace(/<[^>]*>/g, '').trim());
    if (!text) continue;
    const speakerId = speakerLabel;
    if (speakerId && !speakers.has(speakerId)) {
      speakers.set(speakerId, {
        id: speakerId,
        label: speakerLabel,
        displayName: speakerLabel,
        color: generateSpeakerColor(speakerId),
        segmentCount: 0,
      });
    }
    const speaker = speakers.get(speakerId);
    if (speaker) speaker.segmentCount++;
    segments.push({
      id: `segment-${segments.length}`,
      speakerId,
      speakerLabel,
      speakerColor: speaker?.color ?? generateSpeakerColor(speakerId),
      timestamp: startTimestamp,
      startTime,
      endTime,
      text,
      isHighConfidence: false,
    });
  }
  return { segments, speakers: [...speakers.values()], totalDuration, isValid: segments.length > 0 };
}

/**
 * Main parser function for transcription text
 * Parses format like:
 * --- Speaker 1 @ 00:00:00.120 ---
 * --- Speaker 1: Jane Smith @ 00:00:00.120 ---
 * [00:00:00.120] text here [Confidence: 0.69]
 * [00:00:10.919] more text [Confidence: 0.78]
 */
export function parseTranscription(transcriptionText: string): ParsedTranscription {
  if (!transcriptionText || typeof transcriptionText !== 'string') {
    return {
      segments: [],
      speakers: [],
      totalDuration: 0,
      isValid: false,
    };
  }

  if (/^\uFEFF?WEBVTT(?:\s|$)/i.test(transcriptionText)) {
    return parseVtt(transcriptionText);
  }

  const segments: Array<TranscriptionSegment> = [];
  const speakersMap = new Map<string, TranscriptionSpeaker>();
  let maxEndTime = 0;
  let segmentId = 0;

  // Split by speaker sections
  const speakerSections = transcriptionText.split(/---\s*Speaker\s+(\d+|\w+)(?::\s*([^@\r\n]*?))?\s*@\s*([\d:.\s]+)\s*---/);

  // Process alternating speaker info and content
  for (let i = 1; i < speakerSections.length; i += 4) {
    const speakerId = speakerSections[i];
    const displayName = speakerSections[i + 1]?.trim() || undefined;
    const speakerContent = speakerSections[i + 3] || '';

    if (!speakerId || !speakerContent.trim()) continue;

    const speakerLabel = displayName || `Speaker ${speakerId}`;
    if (!speakersMap.has(speakerId)) {
      speakersMap.set(speakerId, {
        id: speakerId,
        label: speakerLabel,
        displayName,
        color: generateSpeakerColor(speakerId),
        segmentCount: 0,
      });
    }

    const speakerColor = speakersMap.get(speakerId)!.color;

    // Split content by timestamp lines
    const lines = speakerContent.split('\n').filter((line) => line.trim());

    for (const line of lines) {
      const timedLine = parseTimedLine(line);
      if (!timedLine?.text) continue;
      const { timestamp, startTime, endTime, text, confidence } = timedLine;
      maxEndTime = Math.max(maxEndTime, endTime);

      const segment: TranscriptionSegment = {
        id: `segment-${segmentId++}`,
        speakerId,
        speakerLabel,
        speakerColor,
        timestamp,
        startTime,
        endTime,
        text,
        confidence,
        isHighConfidence: confidence ? confidence >= 0.75 : false,
      };

      segments.push(segment);
      const speaker = speakersMap.get(speakerId)!;
      speaker.segmentCount++;
    }
  }

  // If no segments found with the detailed format, try simple line-by-line parsing
  if (segments.length === 0) {
    const lines = transcriptionText.split('\n').filter((line) => line.trim());
    const namedSpeakerHeader = /^---\s*(.+?)\s*---$/;
    if (lines.some((line) => namedSpeakerHeader.test(line.trim()))) {
      speakersMap.clear();
      const speakerIds = new Map<string, string>();
      let currentSpeakerId = '1';
      let currentSpeakerLabel = 'Speaker 1';

      for (const line of lines) {
        const header = line.trim().match(namedSpeakerHeader);
        if (header) {
          currentSpeakerLabel = header[1];
          if (!speakerIds.has(currentSpeakerLabel)) {
            speakerIds.set(currentSpeakerLabel, String(speakerIds.size + 1));
          }
          currentSpeakerId = speakerIds.get(currentSpeakerLabel)!;
          continue;
        }

        const timedLine = parseTimedLine(line);
        const { text, confidence } = timedLine ?? extractConfidence(line.trim());
        if (!text) continue;
        maxEndTime = Math.max(maxEndTime, timedLine?.endTime ?? 0);
        if (!speakersMap.has(currentSpeakerId)) {
          speakersMap.set(currentSpeakerId, {
            id: currentSpeakerId,
            label: currentSpeakerLabel,
            displayName: currentSpeakerLabel,
            color: generateSpeakerColor(currentSpeakerId),
            segmentCount: 0,
          });
        }
        const speaker = speakersMap.get(currentSpeakerId)!;
        segments.push({
          id: `segment-${segmentId++}`,
          speakerId: currentSpeakerId,
          speakerLabel: speaker.label,
          speakerColor: speaker.color,
          timestamp: timedLine?.timestamp ?? '00:00:00.000',
          startTime: timedLine?.startTime ?? 0,
          endTime: timedLine?.endTime ?? 0,
          text,
          confidence,
          isHighConfidence: confidence ? confidence >= 0.75 : false,
        });
        speaker.segmentCount++;
      }
    }
  }

  // Plain text without speaker sections.
  if (segments.length === 0) {
    const lines = transcriptionText.split('\n').filter((line) => line.trim());
    const defaultSpeakerId = '1';

    for (const line of lines) {
      if (line.startsWith('---')) continue; // Skip separator lines

      const timedLine = parseTimedLine(line);
      const { text: cleanText, confidence } = timedLine ?? extractConfidence(line);
      const trimmedText = cleanText.trim();

      if (!trimmedText) continue;
      maxEndTime = Math.max(maxEndTime, timedLine?.endTime ?? 0);

      if (!speakersMap.has(defaultSpeakerId)) {
        speakersMap.set(defaultSpeakerId, {
          id: defaultSpeakerId,
          label: 'Speaker 1',
          color: generateSpeakerColor(defaultSpeakerId),
          segmentCount: 0,
        });
      }

      const defaultSpeakerColor = speakersMap.get(defaultSpeakerId)!.color;

      const segment: TranscriptionSegment = {
        id: `segment-${segmentId++}`,
        speakerId: defaultSpeakerId,
        speakerLabel: 'Speaker 1',
        speakerColor: defaultSpeakerColor,
        timestamp: timedLine?.timestamp ?? '00:00:00.000',
        startTime: timedLine?.startTime ?? 0,
        endTime: timedLine?.endTime ?? 0,
        text: trimmedText,
        confidence,
        isHighConfidence: confidence ? confidence >= 0.75 : false,
      };

      segments.push(segment);
      const speaker = speakersMap.get(defaultSpeakerId)!;
      speaker.segmentCount++;
    }
  }

  return {
    segments,
    speakers: Array.from(speakersMap.values()),
    totalDuration: maxEndTime,
    isValid: segments.length > 0,
  };
}

/**
 * Filter segments by speaker
 */
export function filterSegmentsBySpeaker(
  segments: Array<TranscriptionSegment>,
  speakerId: string
): Array<TranscriptionSegment> {
  return segments.filter((seg) => seg.speakerId === speakerId);
}

/**
 * Filter segments by confidence threshold
 */
export function filterSegmentsByConfidence(
  segments: Array<TranscriptionSegment>,
  minConfidence: number
): Array<TranscriptionSegment> {
  return segments.filter(
    (seg) => seg.confidence === undefined || seg.confidence >= minConfidence
  );
}

/**
 * Search segments by text content
 */
export function searchSegments(
  segments: Array<TranscriptionSegment>,
  query: string
): Array<TranscriptionSegment> {
  const lowerQuery = query.toLowerCase();
  return segments.filter((seg) => seg.text.toLowerCase().includes(lowerQuery));
}

/**
 * Get time range for segments
 */
export function getSegmentTimeRange(
  segments: Array<TranscriptionSegment>
): { startTime: number; endTime: number } {
  if (segments.length === 0) {
    return { startTime: 0, endTime: 0 };
  }

  const startTime = Math.min(...segments.map((s) => s.startTime));
  const endTime = Math.max(...segments.map((s) => s.endTime || s.startTime));

  return { startTime, endTime };
}
