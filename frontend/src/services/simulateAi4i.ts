export type Ai4iObservation = {
  productType: "L" | "M" | "H";
  airTemperatureC: number;
  processTemperatureC: number;
  rotationalSpeedRpm: number;
  torqueNm: number;
  toolWearMin: number;
};

function normal(random: () => number) {
  return Math.sqrt(-2 * Math.log(1 - random())) * Math.cos(2 * Math.PI * random());
}

const round2 = (value: number) => Math.round(value * 100) / 100;
const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));

export function simulateAi4i(random = Math.random, thermalDriftC = 0) {
  const variant = random();
  const productType = variant < 0.5 ? "L" : variant < 0.8 ? "M" : "H";
  const air = 26.85 + 2 * normal(random);
  const observation: Ai4iObservation = {
    productType,
    airTemperatureC: round2(air),
    processTemperatureC: round2(air + 10 + normal(random) + thermalDriftC),
    rotationalSpeedRpm: Math.round(clamp(1538 + 180 * normal(random), 1168, 2886)),
    torqueNm: round2(clamp(40 + 10 * normal(random), 3.8, 76.6)),
    toolWearMin: Math.floor(254 * random()),
  };
  const { airTemperatureC, processTemperatureC, rotationalSpeedRpm, torqueNm, toolWearMin } = observation;
  const power = torqueNm * rotationalSpeedRpm * 2 * Math.PI / 60;
  const strainLimit = { L: 11000, M: 12000, H: 13000 }[productType];
  const toolWearFailure = toolWearMin >= 200 && toolWearMin <= 240 && random() < 0.1;
  const randomFailure = random() < 0.001;
  const simulatedFailure = toolWearFailure || randomFailure || power < 3500 || power > 9000
    || toolWearMin * torqueNm > strainLimit
    || (round2(processTemperatureC - airTemperatureC) < 8.6 && rotationalSpeedRpm < 1380);
  return { observation, simulatedFailure };
}
