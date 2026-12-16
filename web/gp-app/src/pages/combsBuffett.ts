/** Static Combs-Buffett card on the Munger page. */

export type CombsBullet = {
  lead?: string
  text: string
}

export type CombsSection = {
  heading: string
  bullets: CombsBullet[]
}

export type CombsQuote = {
  quote: string
  note: string
}

export type CombsSource = {
  label: string
  href: string
}

export const COMBS_BUFFETT: {
  kicker: string
  title: string
  note: string
  sections: CombsSection[]
  quotesTitle: string
  quotes: CombsQuote[]
  sourcesTitle: string
  sources: CombsSource[]
} = {
  kicker: "Podcast · Invest Like the Best",
  title: "Combs-Buffett",
  note: "Todd Combs with Patrick O'Shaughnessy, Invest Like the Best, Dec 15, 2026. Paraphrase unless quoted.",
  sections: [
    {
      heading: "How they judged opportunities",
      bullets: [
        {
          lead: "Qualitative first.",
          text: "Combs says Buffett's deal reviews were \"95 plus percent qualitative.\" They scored business quality, management quality and valuation on a 1–10 shorthand (~9:12).",
        },
        {
          lead: "The five-year question:",
          text: "what will this business look like in five years? Combs says almost all moats erode over time, so a cheap stock can turn expensive, and the reverse. Early on they could underwrite about 7 in 10 businesses five years out. By the late 2010s it was closer to 1 in 10 (~9:53–10:33).",
        },
        {
          lead: "Moat and durability.",
          text: "They looked at only a few simple ratios, such as revenue per employee. \"It was all about the moat, basically, and durability\" (~11:19).",
        },
        {
          lead: "Price as diligence.",
          text: "Buffett assumed a loan book he was buying was bad and priced the deal so it would still work (~35:45). Combs adds that you should assume problems are buried. A great business is itself a margin of safety (~36:24).",
        },
        {
          lead: "Pricing power.",
          text: "Combs says very few businesses truly have it, and most CEOs think they do. Companies can break their pricing power by using too much of it (~37:36–39:03).",
        },
        {
          lead: "A durability screen.",
          text: "Buffett would look at S&P 500 stocks at about 15x earnings or less, with over 50% odds of compounding earnings at least 7% a year for five years and about a 95% chance of higher earnings in five years. Apple, General Dynamics and Walmart came up this way (~14:43).",
        },
        {
          lead: "Simplicity.",
          text: "Buffett remembered \"the things that mattered\" and boiled each deal down to about three points (~17:37).",
        },
        {
          lead: "Deals.",
          text: "Berkshire avoided data rooms and long negotiations. The key questions were pricing power, fat that could be cut, and management (~33:51–35:09).",
        },
        {
          lead: "Concentration.",
          text: "Munger held mostly BYD, Costco and Berkshire. Combs cites the \"20-hole-punch\" card and \"one decision stocks\" (~1:47:44–1:49:41).",
        },
      ],
    },
    {
      heading: "On tech",
      bullets: [
        {
          text: "Durability is hard to underwrite in tech because the rate of change is so high. For mature incumbents, \"change is almost always the enemy of the incumbent\" (Intel is his example) (~11:53–13:26).",
        },
        {
          text: "Munger's ideas of Galilean relativity and the Red Queen effect: a company can be moving fast and still fall behind. Even Snowflake was hard to underwrite five years out (~13:26).",
        },
        {
          text: "Apple: Buffett \"didn't view [it] as a tech company. He was always really, really just phenomenal with brands\" (~14:01).",
        },
        {
          text: "Combs says they may have missed NVIDIA, and that lower odds can be fine when the upside is asymmetric (~15:15).",
        },
        {
          text: "Now at JPMorgan, Combs invests in later-stage companies such as Anthropic. He argues that paying more can be the better bet once the odds of success are much higher (~1:04:28–1:05:49).",
        },
      ],
    },
    {
      heading: "On probabilities and decisions",
      bullets: [
        {
          lead: "Stacked odds.",
          text: "Ten or twelve steps that each have a 95% chance multiply out to under 50%, yet people treat 80–95% as a lock (~1:11:26).",
        },
        {
          lead: "Valuation absorbs what goes wrong.",
          text: "Combs paraphrases Buffett as saying they account for everything going wrong through the price (~1:12:14).",
        },
        {
          lead: "Confidence and competence.",
          text: "\"The stock doesn't care if you own it.\" If you know an industry less well than others, your confidence may not justify the valuation (~1:07:18).",
        },
        {
          lead: "Knowing when to stop.",
          text: "Combs does detailed unit-economics work and will still pass. \"I am not smart enough to figure out nuclear fusion today\" (~1:30:21).",
        },
        {
          lead: "Probability-weighted price.",
          text: "A company can cost 10x more than it did two years ago and still be a better investment once you weight by the odds of success (~56:56).",
        },
        {
          lead: "Admitting error.",
          text: "Munger and Buffett were happy to admit mistakes and credited much of their success to luck (~1:32:01–1:35:00).",
        },
        {
          lead: "One decision vs. three.",
          text: "Selling a compounder forces three decisions: buy, when to sell, and what to buy next (~1:50:22).",
        },
      ],
    },
  ],
  quotesTitle: "Quotes",
  quotes: [
    {
      quote: "It was 95 plus percent qualitative.",
      note: "~8:28–9:12",
    },
    {
      quote: "It was all about the moat, basically, and durability, because that's what you're buying if you're putting a multiple on anything.",
      note: "~11:19",
    },
    {
      quote: "Price is my diligence.",
      note: "Buffett, as recounted by Combs, ~35:45",
    },
    {
      quote: "Most companies do not have pricing power, but most CEOs think that they do to some degree.",
      note: "~38:19–39:03",
    },
    {
      quote: "Obviously, if you take even 10 or 12 things that have a 95% chance of occurring and you multiply that out, it's under 50%.",
      note: "~1:11:26",
    },
    {
      quote: "size is the enemy of alpha.",
      note: "~39:03",
    },
  ],
  sourcesTitle: "Sources",
  sources: [
    {
      label: "Colossus episode page",
      href: "https://colossus.com/episode/the-price-of-certainty/",
    },
    {
      label: "YouTube",
      href: "https://www.youtube.com/watch?v=YYp8i_GjTSA",
    },
  ],
}
