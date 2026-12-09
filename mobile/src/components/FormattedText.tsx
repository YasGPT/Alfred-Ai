import React, {useState} from 'react';
import {Linking, Pressable, ScrollView, StyleSheet, Text, View} from 'react-native';
import {copyTextToClipboard} from '../actions';
import {DARK_THEME, ThemeColors} from '../theme';
import {ArtifactPayload} from './ArtifactModal';
import {CopyIcon, ExpandIcon} from './Icons';

function openExternalUrl(rawUrl: string) {
  const clean = rawUrl.trim();
  if (/^https?:\/\//i.test(clean)) {
    Linking.openURL(clean).catch(() => {});
  }
}

function renderInlineSegments(text: string, keyPrefix: string, colors: ThemeColors) {
  const parts = text.split(
    /(\[[^\]]+\]\(https?:\/\/[^)\s]+\)|https?:\/\/[^\s)]+|\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`]+`|~~[^~]+~~)/g,
  );
  return parts.map((part, idx) => {
    const mdLink = part.match(/^\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)$/);
    if (mdLink) {
      return (
        <Text
          key={`${keyPrefix}-${idx}`}
          onPress={() => openExternalUrl(mdLink[2])}
          style={[styles.linkText, {color: colors.textPrimary}]}>
          {mdLink[1]}
        </Text>
      );
    }
    if (/^https?:\/\/[^\s)]+$/.test(part)) {
      return (
        <Text
          key={`${keyPrefix}-${idx}`}
          onPress={() => openExternalUrl(part)}
          style={[styles.linkText, {color: colors.textPrimary}]}>
          {part}
        </Text>
      );
    }
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <Text
          key={`${keyPrefix}-${idx}`}
          style={[styles.bold, {color: colors.textPrimary}]}>
          {part.slice(2, -2)}
        </Text>
      );
    }
    if (part.startsWith('*') && part.endsWith('*') && part.length > 2) {
      return (
        <Text
          key={`${keyPrefix}-${idx}`}
          style={[styles.italic, {color: colors.textPrimary}]}>
          {part.slice(1, -1)}
        </Text>
      );
    }
    if (part.startsWith('~~') && part.endsWith('~~') && part.length > 4) {
      return (
        <Text
          key={`${keyPrefix}-${idx}`}
          style={[styles.strike, {color: colors.textSecondary}]}>
          {part.slice(2, -2)}
        </Text>
      );
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return (
        <Text
          key={`${keyPrefix}-${idx}`}
          style={[
            styles.inlineCode,
            {backgroundColor: colors.codeBg, color: colors.textPrimary},
          ]}>
          {part.slice(1, -1)}
        </Text>
      );
    }
    return <Text key={`${keyPrefix}-${idx}`}>{part}</Text>;
  });
}

function CodeBlockCard({
  rawBlock,
  colors,
  onOpenArtifact,
  onCopied,
}: {
  rawBlock: string;
  colors: ThemeColors;
  onOpenArtifact?: (artifact: ArtifactPayload) => void;
  onCopied?: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const firstNewline = rawBlock.indexOf('\n');
  const lang =
    firstNewline !== -1 ? rawBlock.slice(0, firstNewline).trim() || 'code' : 'code';
  const codeBody = (firstNewline !== -1 ? rawBlock.slice(firstNewline + 1) : rawBlock).trim();
  const lineCount = codeBody.split('\n').length;
  const isPromptLang = /^(?:markdown|md|prompt|text|txt)$/i.test(lang);
  const isArtifactWorthy = lineCount >= 5 || codeBody.length >= 180;

  const handleCopy = async () => {
    const ok = await copyTextToClipboard(codeBody);
    if (ok) {
      setCopied(true);
      onCopied?.();
      setTimeout(() => setCopied(false), 1600);
    }
  };

  return (
    <View
      style={[
        styles.codeBox,
        {backgroundColor: colors.codeBg, borderColor: colors.border},
      ]}>
      <View
        style={[
          styles.codeHeader,
          {borderBottomColor: colors.border, backgroundColor: colors.card},
        ]}>
        <Text style={[styles.codeLang, {color: colors.textSecondary}]}>
          {lang}
        </Text>
        <View style={styles.codeHeaderActions}>
          {isArtifactWorthy && onOpenArtifact ? (
            <Pressable
              onPress={() =>
                onOpenArtifact({
                  title: isPromptLang ? 'Prompt / Blueprint' : `${lang.toUpperCase()} Snippet`,
                  language: lang,
                  content: codeBody,
                })
              }
              style={styles.codeActionBtn}>
              <ExpandIcon size={12} color={colors.textSecondary} />
              <Text style={[styles.codeActionText, {color: colors.textSecondary}]}>
                Open
              </Text>
            </Pressable>
          ) : null}
          <Pressable onPress={handleCopy} style={styles.codeActionBtn}>
            <CopyIcon size={12} color={colors.textSecondary} bgColor={colors.card} />
            <Text style={[styles.codeActionText, {color: colors.textSecondary}]}>
              {copied ? 'Copied' : 'Copy'}
            </Text>
          </Pressable>
        </View>
      </View>

      <ScrollView horizontal showsHorizontalScrollIndicator>
        <Text
          selectable
          selectionColor={colors.selection}
          style={[styles.codeText, {color: colors.codeText}]}>
          {codeBody}
        </Text>
      </ScrollView>
    </View>
  );
}

function parseTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map(c => c.trim());
}

function isTableSeparator(line: string): boolean {
  const cells = parseTableRow(line);
  return cells.length > 0 && cells.every(c => /^:?-{2,}:?$/.test(c));
}

function MarkdownTable({
  rows,
  colors,
  keyPrefix,
}: {
  rows: string[][];
  colors: ThemeColors;
  keyPrefix: string;
}) {
  if (rows.length === 0) return null;
  const colCount = Math.max(...rows.map(r => r.length));
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator
      style={[
        styles.tableWrap,
        {borderColor: colors.border, backgroundColor: colors.codeBg},
      ]}>
      <View>
        {rows.map((cells, rIdx) => {
          const isHeader = rIdx === 0;
          return (
            <View
              key={`${keyPrefix}-r-${rIdx}`}
              style={[
                styles.tableRow,
                isHeader && {backgroundColor: colors.card},
                rIdx > 0 && {borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border},
              ]}>
              {Array.from({length: colCount}).map((_, cIdx) => (
                <View
                  key={`${keyPrefix}-c-${rIdx}-${cIdx}`}
                  style={[
                    styles.tableCell,
                    cIdx > 0 && {borderLeftWidth: StyleSheet.hairlineWidth, borderLeftColor: colors.border},
                  ]}>
                  <Text
                    selectable
                    style={[
                      styles.tableText,
                      {color: colors.textPrimary},
                      isHeader && styles.bold,
                    ]}>
                    {renderInlineSegments(cells[cIdx] ?? '', `${keyPrefix}-${rIdx}-${cIdx}`, colors)}
                  </Text>
                </View>
              ))}
            </View>
          );
        })}
      </View>
    </ScrollView>
  );
}

/**
 * Rich ChatGPT / Claude Markdown renderer with copyable/expandable code blocks,
 * horizontally scrollable tables, clickable links, blockquotes, and selectable text.
 */
export function FormattedMessageText({
  text,
  textStyle,
  colors = DARK_THEME,
  onOpenArtifact,
  onCopied,
}: {
  text: string;
  textStyle?: object;
  colors?: ThemeColors;
  onOpenArtifact?: (artifact: ArtifactPayload) => void;
  onCopied?: () => void;
}) {
  const blocks = text.split(/```/);

  return (
    <View style={styles.container}>
      {blocks.map((block, bIdx) => {
        if (bIdx % 2 === 1) {
          return (
            <CodeBlockCard
              key={`code-${bIdx}`}
              rawBlock={block}
              colors={colors}
              onOpenArtifact={onOpenArtifact}
              onCopied={onCopied}
            />
          );
        }

        const lines = block.split('\n');
        const nodes: React.ReactNode[] = [];

        for (let lIdx = 0; lIdx < lines.length; lIdx++) {
          const key = `${bIdx}-${lIdx}`;
          const trimmed = lines[lIdx].trim();
          if (!trimmed) {
            nodes.push(<View key={key} style={styles.spacer} />);
            continue;
          }

          // Markdown table detection
          if (
            trimmed.includes('|') &&
            lIdx + 1 < lines.length &&
            isTableSeparator(lines[lIdx + 1])
          ) {
            const tableRows: string[][] = [parseTableRow(trimmed)];
            lIdx += 2;
            while (lIdx < lines.length && lines[lIdx].trim().includes('|')) {
              tableRows.push(parseTableRow(lines[lIdx]));
              lIdx++;
            }
            lIdx -= 1;
            nodes.push(
              <MarkdownTable
                key={`tbl-${key}`}
                rows={tableRows}
                colors={colors}
                keyPrefix={key}
              />,
            );
            continue;
          }

          if (/^-{3,}$/.test(trimmed)) {
            nodes.push(
              <View key={key} style={[styles.hr, {backgroundColor: colors.border}]} />,
            );
            continue;
          }

          if (/^>\s*/.test(trimmed)) {
            const quoteText = trimmed.replace(/^>\s*/, '');
            nodes.push(
              <View
                key={key}
                style={[styles.blockquote, {borderLeftColor: colors.borderStrong}]}>
                <Text
                  selectable
                  selectionColor={colors.selection}
                  style={[styles.quoteText, {color: colors.textSecondary}, textStyle]}>
                  {renderInlineSegments(quoteText, key, colors)}
                </Text>
              </View>,
            );
            continue;
          }

          if (/^#{1,3}\s+/.test(trimmed)) {
            const heading = trimmed.replace(/^#{1,3}\s+/, '');
            nodes.push(
              <Text
                key={key}
                selectable
                selectionColor={colors.selection}
                style={[styles.heading, {color: colors.textPrimary}]}>
                {renderInlineSegments(heading, key, colors)}
              </Text>,
            );
            continue;
          }

          if (/^[-•*]\s+/.test(trimmed)) {
            const itemText = trimmed.replace(/^[-•*]\s+/, '');
            nodes.push(
              <View key={key} style={styles.bulletRow}>
                <Text style={[styles.bulletDot, {color: colors.textSecondary}]}>•</Text>
                <Text
                  selectable
                  selectionColor={colors.selection}
                  style={[styles.body, styles.flexText, {color: colors.textPrimary}, textStyle]}>
                  {renderInlineSegments(itemText, key, colors)}
                </Text>
              </View>,
            );
            continue;
          }

          const numMatch = trimmed.match(/^(\d+\.)\s+(.*)$/);
          if (numMatch) {
            nodes.push(
              <View key={key} style={styles.bulletRow}>
                <Text style={[styles.numPrefix, {color: colors.textSecondary}]}>
                  {numMatch[1]}
                </Text>
                <Text
                  selectable
                  selectionColor={colors.selection}
                  style={[styles.body, styles.flexText, {color: colors.textPrimary}, textStyle]}>
                  {renderInlineSegments(numMatch[2], key, colors)}
                </Text>
              </View>,
            );
            continue;
          }

          nodes.push(
            <Text
              key={key}
              selectable
              selectionColor={colors.selection}
              style={[styles.body, {color: colors.textPrimary}, textStyle]}>
              {renderInlineSegments(trimmed, key, colors)}
            </Text>,
          );
        }

        return nodes;
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  container: {gap: 6},
  spacer: {height: 4},
  body: {fontSize: 15.5, lineHeight: 23.5},
  flexText: {flex: 1},
  bold: {fontWeight: '700'},
  italic: {fontStyle: 'italic'},
  strike: {textDecorationLine: 'line-through'},
  linkText: {textDecorationLine: 'underline', fontWeight: '600'},
  heading: {
    fontSize: 16.5,
    fontWeight: '700',
    lineHeight: 23,
    marginTop: 4,
  },
  inlineCode: {fontFamily: 'monospace', fontSize: 13.5},
  codeBox: {
    borderWidth: 1,
    borderRadius: 12,
    overflow: 'hidden',
    marginVertical: 4,
  },
  codeHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  codeLang: {
    fontSize: 11.5,
    fontWeight: '600',
    textTransform: 'lowercase',
  },
  codeHeaderActions: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  codeActionBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    paddingVertical: 2,
  },
  codeActionText: {
    fontSize: 11.5,
    fontWeight: '600',
  },
  codeText: {
    fontFamily: 'monospace',
    fontSize: 13,
    lineHeight: 19.5,
    padding: 12,
  },
  tableWrap: {
    borderWidth: 1,
    borderRadius: 10,
    marginVertical: 4,
  },
  tableRow: {
    flexDirection: 'row',
    alignItems: 'stretch',
  },
  tableCell: {
    minWidth: 110,
    maxWidth: 220,
    paddingHorizontal: 10,
    paddingVertical: 7,
  },
  tableText: {
    fontSize: 13.5,
    lineHeight: 19,
  },
  blockquote: {
    borderLeftWidth: 3,
    paddingLeft: 10,
    paddingVertical: 2,
    marginVertical: 2,
  },
  quoteText: {
    fontSize: 15,
    lineHeight: 22,
    fontStyle: 'italic',
  },
  hr: {
    height: StyleSheet.hairlineWidth,
    marginVertical: 6,
  },
  bulletRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 8,
    paddingLeft: 2,
  },
  bulletDot: {fontSize: 15.5, lineHeight: 23.5},
  numPrefix: {
    fontSize: 14.5,
    fontWeight: '600',
    lineHeight: 23.5,
    minWidth: 18,
  },
});
