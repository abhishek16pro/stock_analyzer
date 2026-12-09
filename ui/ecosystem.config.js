module.exports = {
  apps: [
    {
      name: "Stock-Analyzer-UI",
      script: "npm",
      args: "start",
      env: {
        NODE_ENV: "production",
        PORT: 9000
      }
    }
  ]
};