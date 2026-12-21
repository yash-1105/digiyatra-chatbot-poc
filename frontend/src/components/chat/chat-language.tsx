"use client";
import { createContext, useContext } from "react";
import type { Locale } from "@/lib/i18n/dictionary";

export const ChatLanguage = createContext<Locale>("en");
const labels = {
  en: {
    title: "Digi Yatra Assistant", approved: "Answers from approved sources", clear: "Clear conversation", close: "Close assistant",
    clearQuestion: "Clear this conversation?", clearButton: "Clear", cancel: "Cancel", conversation: "Conversation",
    historyNote: "This conversation is saved only on this browser for 7 days (personal details are not saved). Use the clear button on shared devices.",
    welcome: "Namaste! Welcome to Digi Yatra.", greeting: "I can help with registration, boarding passes, the airport journey, privacy and troubleshooting. Please don’t share personal details such as Aadhaar numbers.",
    suggestions: "Suggested questions", input: "Type your question", placeholder: "Ask about Digi Yatra…", send: "Send message",
    hint: "Enter to send · Shift+Enter for a new line", remaining: "characters left", typing: "The assistant is typing…",
    resolved: "Did this resolve your issue?", yes: "Yes", no: "No", thanks: "Thank you for your feedback.",
    unresolved: "Sorry this didn't resolve your issue. You can:", rephrase: "Rephrase your question or ask about one specific step.",
    email: "Email customer care at", device: "with your device model and app version. Never share Aadhaar numbers or OTPs.",
    gate: "For problems at an airport gate, ask the airport staff on site.", support: "Support & Contact information",
    feedbackError: "Couldn't send — please try again.", retry: "Retry", notSent: "Not sent.",
    sources: "Sources", sourceFile: "Source file:", newTab: "opens in a new tab",
    videoAttribution: "Digi Yatra Foundation on YouTube", watchVideo: "Watch video",
    sourceKinds: { website: "Official website", government: "Government publication", press: "Government publication",
      faq: "FAQ", section: "Official website", social_post: "Official social media post", video: "YouTube video",
      transcript: "Video transcript", account_profile: "Official channel", primary_faq: "FAQ document" } as Record<string, string>,
    at: "at",
    you: "You said:", assistant: "Assistant said:", open: "Open Digi Yatra Assistant", closeLauncher: "Close Digi Yatra Assistant", ask: "Ask Digi Yatra Assistant",
    personalData: "Your message seems to contain personal information, so it was not sent to the assistant or saved. Please remove details such as names, phone numbers, Aadhaar, passport or booking numbers, OTPs and passwords, then try again.",
    requestError: "The selected AI provider could not respond. Please try again shortly.",
  },
  hi: {
    title: "डिजी यात्रा सहायक", approved: "स्वीकृत स्रोतों पर आधारित जवाब", clear: "बातचीत मिटाएँ", close: "सहायक बंद करें",
    clearQuestion: "यह बातचीत मिटाएँ?", clearButton: "मिटाएँ", cancel: "रद्द करें", conversation: "बातचीत",
    historyNote: "यह बातचीत केवल इसी ब्राउज़र में 7 दिनों के लिए सहेजी जाती है (व्यक्तिगत विवरण सहेजे नहीं जाते)। साझा डिवाइस पर मिटाएँ बटन का उपयोग करें।",
    welcome: "नमस्ते! डिजी यात्रा में आपका स्वागत है।", greeting: "पंजीकरण, बोर्डिंग पास, एयरपोर्ट की प्रक्रिया, गोपनीयता और ऐप की समस्याओं में मदद के लिए पूछें। कृपया आधार नंबर जैसी निजी जानकारी साझा न करें।",
    suggestions: "आप ये सवाल पूछ सकते हैं", input: "अपना सवाल लिखें", placeholder: "डिजी यात्रा के बारे में पूछें…", send: "संदेश भेजें",
    hint: "भेजने के लिए Enter · नई पंक्ति के लिए Shift+Enter", remaining: "अक्षर बाकी", typing: "सहायक जवाब लिख रहा है…",
    resolved: "क्या आपकी समस्या हल हुई?", yes: "हाँ", no: "नहीं", thanks: "आपकी प्रतिक्रिया के लिए धन्यवाद।",
    unresolved: "आपकी समस्या हल नहीं हुई। आप ये कर सकते हैं:", rephrase: "सवाल दूसरे शब्दों में या किसी एक चरण के बारे में पूछें।",
    email: "ग्राहक सहायता को ईमेल करें:", device: "अपने डिवाइस का मॉडल और ऐप का संस्करण बताएँ। आधार नंबर या ओटीपी कभी साझा न करें।",
    gate: "एयरपोर्ट गेट पर समस्या हो तो वहाँ के कर्मचारियों से पूछें।", support: "सहायता और संपर्क जानकारी",
    feedbackError: "प्रतिक्रिया नहीं भेजी जा सकी — फिर प्रयास करें।", retry: "फिर प्रयास करें", notSent: "नहीं भेजा गया।",
    sources: "स्रोत", sourceFile: "स्रोत फ़ाइल:", newTab: "नए टैब में खुलता है",
    videoAttribution: "YouTube पर डिजी यात्रा फ़ाउंडेशन", watchVideo: "वीडियो देखें",
    sourceKinds: { website: "आधिकारिक वेबसाइट", government: "सरकारी प्रकाशन", press: "सरकारी प्रकाशन", faq: "अक्सर पूछे जाने वाले प्रश्न",
      section: "आधिकारिक वेबसाइट", social_post: "आधिकारिक सोशल मीडिया पोस्ट", video: "यूट्यूब वीडियो",
      transcript: "वीडियो ट्रांसक्रिप्ट", account_profile: "आधिकारिक चैनल", primary_faq: "एफ़एक्यू दस्तावेज़" } as Record<string, string>,
    at: "समय",
    you: "आपका सवाल:", assistant: "सहायक का जवाब:", open: "डिजी यात्रा सहायक खोलें", closeLauncher: "डिजी यात्रा सहायक बंद करें", ask: "डिजी यात्रा सहायक से पूछें",
    personalData: "आपके संदेश में निजी जानकारी लग रही है, इसलिए इसे न तो सहायक को भेजा गया और न ही सहेजा गया। कृपया नाम, फ़ोन नंबर, आधार, पासपोर्ट या बुकिंग नंबर, ओटीपी और पासवर्ड जैसी जानकारी हटाकर फिर से पूछें।",
    requestError: "चुने गए AI प्रदाता से जवाब नहीं मिला। कृपया थोड़ी देर बाद फिर प्रयास करें।",
  },
};
export function useChatText() { return labels[useContext(ChatLanguage)]; }
export const hindiStarters = ["डिजी यात्रा में पंजीकरण कैसे करूँ?", "बोर्डिंग पास की PDF कैसे अपलोड करूँ?", "मेरा डेटा कहाँ संग्रहीत होता है?", "मेरे बोर्डिंग पास का नाम आधार से मेल नहीं खाता"];
