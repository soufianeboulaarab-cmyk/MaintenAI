export type ReplayCut = { session: string; seconds: number; reference: number; score: number; alert: boolean };
export type SpindleCut = ReplayCut & { velocityMmS: number; accelerationMmS2: number };
export type VibrationReplay = { chatter: ReplayCut[]; spindle: SpindleCut[] };

function randomInteger(min: number, max: number, random: () => number) {
  return min + Math.floor(random() * (max - min + 1));
}

function replaySessions<T extends ReplayCut>(cuts: readonly T[], random: () => number) {
  const sessions = new Map<string, T[]>();
  for (const cut of cuts) {
    const session = sessions.get(cut.session) ?? [];
    session.push(cut);
    sessions.set(cut.session, session);
  }

  let round: T[] = [];
  let position = 0;
  return () => {
    if (!sessions.size) return null;
    if (position === round.length) {
      const order = [...sessions.values()];
      for (let i = order.length - 1; i > 0; i--) {
        const j = randomInteger(0, i, random);
        [order[i], order[j]] = [order[j], order[i]];
      }
      if (order.length > 1 && order[0][0].session === round.at(-1)?.session) {
        [order[0], order[1]] = [order[1], order[0]];
      }
      round = order.flat();
      position = 0;
    }
    return round[position++];
  };
}

export function createMachineToolScenario(replay: VibrationReplay | null, random = Math.random) {
  const chatter = replaySessions(replay?.chatter ?? [], random);
  const spindle = replaySessions(replay?.spindle ?? [], random);
  let thermalDriftC = 0;
  let remaining = randomInteger(6, 12, random);

  return () => {
    if (remaining === 0) {
      thermalDriftC = thermalDriftC ? 0 : (random() < 0.5 ? -4 : 4);
      remaining = thermalDriftC ? randomInteger(4, 10, random) : randomInteger(8, 24, random);
    }
    remaining--;
    return { thermalDriftC, chatter: chatter(), spindle: spindle() };
  };
}
