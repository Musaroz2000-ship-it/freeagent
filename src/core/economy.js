// Central economy tuning. Every cash value in the game comes from here so the
// balance can be audited and documented in one place.

export const STARTING_CASH = 300;

export const PRICES = {
  pistol: 150,
  pistolAmmo: 40,
  pistolAmmoCount: 30,
  smg: 900,
  smgAmmo: 90,
  smgAmmoCount: 60,
  armor: 120,
  burger: 25,
  medkit: 100,
  hospital: 75,
  safehouse: 1500,
  cars: {
    sedan: 1500,
    muscle: 3500,
    motorcycle: 3000,
    sports: 5200,
  },
};

export const PAYOUTS = {
  story: {
    carDelivery: 800,
    packages: 1000,
    escape: 1800,
    protect: 1500,
    vanDelivery: 2000,
    finalEscape: 3000,
  },
  storyXp: {
    carDelivery: 100,
    packages: 150,
    escape: 250,
    protect: 200,
    vanDelivery: 220,
    finalEscape: 350,
  },
  taxi: { min: 200, max: 300, xp: 30 },
  courier: { baseMin: 260, baseMax: 340, bonusCap: 160, xp: 40 },
};

export const JOB_TIMERS = {
  taxiPickup: 100,
  taxiDrive: 130,
  courierPickup: 70,
  courierDeliver: 85,
};

export const FEES = {
  wastedFraction: 0.1,
  wastedCap: 500,
  bustedFraction: 0.1,
  bustedCap: 500,
  repairPerPoint: 3,
  repairMin: 40,
  repairMax: 400,
};

export const STORY_PAYOUT_TOTAL = Object.values(PAYOUTS.story).reduce((a, b) => a + b, 0);
